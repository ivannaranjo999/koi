"""Deploys driven by the engine loop (T-461): triggers, failures, restarts. Harmless commands, no network."""

import datetime as dt
import shutil
import time
from pathlib import Path

import pytest

from koi import deploy_config, deploy_process, deploys, gitcore, gitops, paths
from koi.engine import Engine
from koi.release import ReleaseLock

from conftest import git
from engine_helpers import FixedBudget, happy_agent, late_pid, make_engine, run_until_quiet


@pytest.fixture
def out(tmp_path):
    return tmp_path / "deployed.txt"


def no_agent(role, spec):
    raise AssertionError("no agent expected")


def engine(cfg, script=no_agent, **envs):
    cfg.deploy = deploy_config.parse(envs)
    e = make_engine(cfg, script)
    e.sent = []
    e.notify = lambda text, ticket_id=None, kind="notice", push=True, short="": e.sent.append((kind, push, text))
    return e


def commit(repo, name="x"):
    git("commit", "-q", "--allow-empty", "-m", name, cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo)


def finish(e, env="dev", timeout=20):
    """Tick deploys until this environment has a result and nothing else is due."""
    end = time.monotonic() + timeout
    while True:
        e.deploy_tick()
        if deploys.load(e.store, env).get("state") in ("ok", "failed"):
            return deploys.load(e.store, env)
        assert time.monotonic() < end, deploys.load(e.store, env)
        time.sleep(0.02)


def kinds(e, kind):
    return [x for x in e.sent if x[0] == kind]


def results(e):
    return [r["message"] for r in reversed(e.store.events(200)) if r["kind"] == "deploy"]


def shift(e, env, seconds):
    state = deploys.load(e.store, env)
    state["step_started"] = (deploys.now() - dt.timedelta(seconds=seconds)).isoformat()
    deploys.save(e.store, env, state)


# ------------------------------------------------------------------ triggers
def test_after_a_koi_merge_the_merged_commit_is_deployed_once(cfg, out):
    e = engine(cfg, happy_agent, dev={"run": f"echo $KOI_SHA $KOI_ENV ${{KOI_TAG:-none}} >> {out}; ls >> {out}",
                                      "after": "merge"})
    cfg.git.auto_merge = True
    e.tick()
    t = e.board.create("Ship it")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    state = finish(e)
    for _ in range(5):
        e.tick()
    sha = git("rev-parse", "HEAD", cwd=cfg.repo)
    assert out.read_text().split() == [sha, "dev", "none", "README.md", "feature.py"]  # a checkout of that commit
    assert state["good_sha"] == sha and not state["open"] and state["duration_s"] >= 0
    assert results(e) == [f"deploy-dev: ok: deployed {sha[:7]}"]
    assert [push for _, push, _ in kinds(e, "deploy_ok")] == [False] and not kinds(e, "deploy_failed")
    assert not list(cfg.runs_dir.glob("deploy-*"))


def test_after_a_release_the_tag_is_deployed_once(cfg, out):
    git("tag", "v0.1.0", cwd=cfg.repo)
    e = engine(cfg, prod={"run": f"echo $KOI_TAG $KOI_SHA >> {out}", "after": "release"})
    e.deploy_tick()
    sha = commit(cfg.repo)
    e.deploy_tick()
    assert not out.exists()  # a commit is not a release
    lock = ReleaseLock(cfg.release_lock_path, "koi release", 60)
    lock.acquire()
    git("tag", "-a", "v0.2.0", "-m", "x", cwd=cfg.repo)
    e.deploy_tick()
    assert "state" not in deploys.load(e.store, "prod")  # not published yet
    lock.release()
    assert finish(e, "prod")["good_tag"] == "v0.2.0"
    git("tag", "-d", "v0.2.0", cwd=cfg.repo)  # never back to v0.1.0
    for _ in range(3):
        e.deploy_tick()
    assert out.read_text() == f"v0.2.0 {sha}\n"


def test_first_release_ever_is_deployed(cfg, out):
    e = engine(cfg, prod={"run": f"echo $KOI_TAG >> {out}", "after": "release"})
    e.deploy_tick()
    git("tag", "v0.1.0", cwd=cfg.repo)
    finish(e, "prod")
    assert out.read_text() == "v0.1.0\n"


def test_new_settings_never_deploy(cfg, out):
    git("tag", "v1.0.0", cwd=cfg.repo)
    run = f"echo $KOI_ENV >> {out}"
    e = engine(cfg, dev={"run": run, "after": "merge"}, prod={"run": run, "after": "release"}, old={"run": run})
    e.deploy_tick()
    commit(cfg.repo)
    git("tag", "v1.1.0", cwd=cfg.repo)
    # every trigger changes in the same moment as new commits and tags arrive
    cfg.deploy = deploy_config.parse({"dev": {"run": run, "after": "release"}, "prod": {"run": run, "after": "merge"},
                                      "old": {"run": run, "after": "merge"}})
    for _ in range(3):
        e.deploy_tick()
    # removed, and back later
    saved, cfg.deploy = cfg.deploy, {}
    e.deploy_tick()
    commit(cfg.repo)
    cfg.deploy = saved
    for _ in range(3):
        e.deploy_tick()
    assert not out.exists() and results(e) == []


def test_what_is_already_on_the_remote_is_not_new(cfg, out, tmp_path):
    remote, other = tmp_path / "remote.git", tmp_path / "other"
    git("clone", "-q", "--bare", str(cfg.repo), str(remote), cwd=tmp_path)
    git("remote", "add", "origin", str(remote), cwd=cfg.repo)
    git("fetch", "-q", "origin", cwd=cfg.repo)
    git("clone", "-q", str(remote), str(other), cwd=tmp_path)
    commit(other)
    git("push", "-q", "origin", "main", cwd=other)
    e = engine(cfg, dev={"run": f"echo $KOI_SHA >> {out}", "after": "merge"})
    e.deploy_tick()
    gitops.fetch_remote(cfg.repo, "origin")
    e.deploy_tick()
    assert not out.exists() and "state" not in deploys.load(e.store, "dev")
    sha = commit(other)  # a person's push counts
    git("push", "-q", "origin", "main", cwd=other)
    gitops.fetch_remote(cfg.repo, "origin")
    assert finish(e)["sha"] == sha


def test_two_commits_during_a_deploy_cause_one_more(cfg, out, tmp_path):
    go = tmp_path / "go"
    e = engine(cfg, dev={"run": f"echo $KOI_SHA >> {out}; until [ -e {go} ]; do sleep 0.05; done", "after": "merge"},
               two={"run": "echo two", "after": "merge"})
    e.deploy_tick()
    first = commit(cfg.repo)
    e.deploy_tick()
    commit(cfg.repo)
    e.deploy_tick()
    newest = commit(cfg.repo)
    e.deploy_tick()
    assert "state" not in deploys.load(e.store, "two")  # one deploy at a time per project
    go.touch()
    finish(e)
    end = time.monotonic() + 20
    while len(results(e)) < 3 and time.monotonic() < end:
        e.deploy_tick()
        time.sleep(0.02)
    for _ in range(5):
        e.deploy_tick()
    assert out.read_text().split() == [first, newest]
    assert results(e).count(f"deploy-two: ok: deployed {newest[:7]}") == 1 and len(results(e)) == 3


def test_manual_waits_for_a_request(cfg, out):
    e = engine(cfg, old={"run": f"echo $KOI_SHA >> {out}"})
    e.deploy_tick()
    sha = commit(cfg.repo)
    e.deploy_tick()
    assert not out.exists()
    for n in (1, 2):  # the same commit again: a person may
        deploys.request(e.store, "old", "ann")
        assert deploys.load(e.store, "old").get("by") in (None, "ann")
        e.deploy_tick()
        assert finish(e, "old")["by"] == "ann"
        e.deploy_tick()
        assert out.read_text().split() == [sha] * n


def test_a_request_without_a_release_fails_clearly(cfg):
    e = engine(cfg, prod={"run": "echo x", "after": "release"})
    deploys.request(e.store, "prod", "ann")
    assert "no vX.Y.Z release tag" in finish(e, "prod")["result"]
    assert len(kinds(e, "deploy_failed")) == 1


@pytest.mark.parametrize("key,value", [("paused", "1"), ("paused_until", "2999-01-01T00:00:00+00:00")])
def test_pauses_do_not_hold_deploys_as_they_do_not_hold_merges(cfg, out, key, value):
    e = engine(cfg, dev={"run": f"echo x >> {out}", "after": "merge"})
    e.store.set(key, value)
    e.tick()
    commit(cfg.repo)
    e.tick()
    assert finish(e)["state"] == "ok" and out.exists()


def test_no_environments_no_git_call(cfg, monkeypatch):
    e = engine(cfg)
    for module in (gitops, gitcore):  # gitops has its own binding, the other git modules call gitcore.git
        monkeypatch.setattr(module, "git", lambda *a, **k: pytest.fail("git was called"))
    e.deploy_tick()
    assert e._deploy_error is None


# ------------------------------------------------------------------ failures
def failed_once(e, cfg, env="dev"):
    state = deploys.load(e.store, env)
    assert state["state"] == "failed" and state["open"]
    for _ in range(5):
        e.deploy_tick()
    assert len(results(e)) == 1 and len(kinds(e, "deploy_failed")) == 1  # no retry, one notification
    kind, push, text = kinds(e, "deploy_failed")[0]
    assert push and env in text and state["sha"][:7] in text and f"job run deploy-{env}" in text
    assert not list(cfg.runs_dir.glob("deploy-*"))
    return text


def start(e, cfg):
    e.deploy_tick()
    sha = commit(cfg.repo)
    e.deploy_tick()
    return sha


def test_exit_code(cfg, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    cfg.secrets["GITHUB_TOKEN"] = "ghp_project"
    e = engine(cfg, dev={"run": "echo disk full 123:abc ghp_project; exit 4", "after": "merge", "health": "true"})
    start(e, cfg)
    state = finish(e)
    assert state["result"] == "exit code 4" and state["output"] == "disk full *** ***"
    assert "disk full *** ***" in failed_once(e, cfg) and "good_sha" not in state
    # a later success clears it
    cfg.deploy = deploy_config.parse({"dev": {"run": "true", "after": "merge", "health": "true"}})
    sha = commit(cfg.repo)
    e.deploy_tick()
    state = finish(e)
    assert state["result"] == f"deployed {sha[:7]}, healthy" and not state["open"] and state["output"] == ""


def test_timeout_ends_the_command(cfg):
    e = engine(cfg, dev={"run": "sleep 60", "after": "merge", "timeout_min": 1})
    start(e, cfg)
    state = deploys.load(e.store, "dev")
    folder = Path(state["folder"])
    while deploy_process.pid(folder, "deploy") is None:
        time.sleep(0.02)
    e.deploy_tick()
    assert deploys.load(e.store, "dev")["state"] == "running"
    shift(e, "dev", 61)
    e.deploy_tick()
    assert "timed out after 1 min" in failed_once(e, cfg)
    assert not deploy_process.running(folder, "deploy")


def test_unhealthy(cfg):
    e = engine(cfg, dev={"run": "true", "after": "merge", "health": "echo 502; exit 22", "health_wait_s": 1})
    start(e, cfg)
    state = finish(e)
    assert state["step"] == "health" and "good_sha" not in state
    text = failed_once(e, cfg)
    assert "deployed, but the health check failed: exit code 22" in text and "502" in text


def test_a_hanging_health_command_ends(cfg):
    e = engine(cfg, dev={"run": "true", "after": "merge", "health": "sleep 60", "health_wait_s": 1})
    start(e, cfg)
    while deploys.load(e.store, "dev")["step"] != "health":
        e.deploy_tick()
        time.sleep(0.02)
    time.sleep(0.3)
    shift(e, "dev", 30)
    e.deploy_tick()
    assert "deployed, but the health check failed: no answer in time" in failed_once(e, cfg)


@pytest.mark.parametrize("step", ["deploy", "health"])
def test_a_pid_written_while_koi_looks_is_not_an_interruption(cfg, tmp_path, monkeypatch, step):
    go = tmp_path / "go"
    wait = f"until [ -e {go} ]; do sleep 0.02; done"
    e = engine(cfg, dev={"run": wait if step == "deploy" else "true", "after": "merge",
                         "health": wait if step == "health" else "true"})
    start(e, cfg)
    while deploys.load(e.store, "dev")["step"] != step:
        e.deploy_tick()
        time.sleep(0.02)
    late_pid(monkeypatch, Path(deploys.load(e.store, "dev")["folder"]), step)
    for _ in range(2):  # the look without a pid, then the one with it
        e.deploy_tick()
        state = deploys.load(e.store, "dev")
        assert (state["state"], state["step"], state["result"]) == ("running", step, "")
    go.touch()
    assert finish(e)["state"] == "ok" and not kinds(e, "deploy_failed")


def test_interrupted_is_a_failure_and_not_run_again(cfg):
    e = engine(cfg, dev={"run": "kill -9 $PPID", "after": "merge"})  # ends the wrapper: no exit file
    start(e, cfg)
    assert "interrupted" in finish(e)["result"]
    failed_once(e, cfg)


def test_a_crash_before_the_command_started_is_interrupted(cfg, monkeypatch):
    e = engine(cfg, dev={"run": "true", "after": "merge"})
    e.deploy_tick()
    commit(cfg.repo)
    monkeypatch.setattr(deploys, "new_folder", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):  # koi is killed right after it saved the state
        e.deploy_tick()
    monkeypatch.undo()
    assert "interrupted" in finish(e)["result"]
    failed_once(e, cfg)


def test_cannot_start(cfg, monkeypatch):
    e = engine(cfg, dev={"run": "true", "after": "merge"})
    e.deploy_tick()
    commit(cfg.repo)

    def full(*a, **k):
        raise OSError("no space left")

    monkeypatch.setattr(deploy_process, "start", full)
    e.deploy_tick()
    assert "could not start: no space left" in failed_once(e, cfg)


def test_errors_never_leave_the_tick_and_are_logged_once(cfg, monkeypatch):
    e = engine(cfg, dev={"run": "true", "after": "merge"})
    monkeypatch.setattr(e, "_base_sha", lambda: 1 / 0)
    for _ in range(3):
        e.tick()
    assert [r["message"] for r in e.store.events(50) if r["kind"] == "deploy_error"] == \
        ["ZeroDivisionError: division by zero"]


# ------------------------------------------------------------------ restart, host
def test_a_new_engine_goes_on_with_a_running_deploy(cfg, out, tmp_path):
    go = tmp_path / "go"
    e = engine(cfg, dev={"run": f"echo start >> {out}; until [ -e {go} ]; do sleep 0.05; done; echo end >> {out}",
                         "after": "merge"})
    start(e, cfg)
    e.stop_background()  # koi restarts itself: the deploy goes on
    e.clear_stale_workspaces()
    again = Engine(cfg, runner=e.runner, budget=FixedBudget(), notifier=e.notify, store=type(e.store)(cfg.db_path))
    for _ in range(3):
        again.deploy_tick()
    assert deploys.load(again.store, "dev")["state"] == "running"
    cfg.deploy = {}  # even when its settings are gone
    again.deploy_tick()
    assert deploys.load(again.store, "dev")["state"] == "running"
    go.touch()
    assert finish(again)["state"] == "ok"
    assert out.read_text().split() == ["start", "end"]
    again.deploy_tick()
    assert deploys.known(again.store) == []


def test_runs_on_the_host_without_koi_secrets(cfg, out, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok-secret")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/ssh-agent")
    cfg.runner.kind = "docker"
    e = engine(cfg, dev={"run": f"env > {out}", "after": "merge", "health": f"env > {out}.health"})
    e.runner.run_command = lambda *a, **k: pytest.fail("deploys never run in the agent image")
    sha = start(e, cfg)
    finish(e)
    for text in (out.read_text(), out.with_name(out.name + ".health").read_text()):
        assert f"KOI_SHA={sha}\n" in text and "SSH_AUTH_SOCK=/tmp/ssh-agent\n" in text and "tok-secret" not in text


def test_logs_are_kept_in_the_project_state(cfg):
    e = engine(cfg, dev={"run": "echo hello", "after": "merge"})
    start(e, cfg)
    log = Path(finish(e)["log"])
    assert log.read_text() == "hello\n" and paths.deploys_dir(cfg.name) in log.parents
    shutil.rmtree(paths.deploys_dir(cfg.name))
    e.deploy_tick()
    assert e._deploy_error is None
