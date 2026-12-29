"""Deploy state, requests, targets and the detached process (T-461). Harmless commands only."""

import json
import os
import signal
import subprocess
import time

import pytest

from koi import deploy_process as process
from koi import deploys, gitcore, paths
from koi.deploy_config import DeployEnv
from koi.release import ReleaseLock
from koi.store import Store

from conftest import git
from engine_helpers import late_pid


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "koi.db")


def wait_exit(folder, step, timeout=15):
    end = time.monotonic() + timeout
    while process.exit_code(folder, step) is None:
        assert time.monotonic() < end, "the command did not end"
        time.sleep(0.02)
    return process.exit_code(folder, step)


# ------------------------------------------------------------------ store
def test_a_request_is_pending_until_its_id_is_in_the_state(store):
    assert deploys.pending_request(store, "dev", {}) is None
    first = deploys.request(store, "dev", "ann")
    assert deploys.pending_request(store, "dev", {})["by"] == "ann"
    assert deploys.pending_request(store, "dev", {"request": first["id"]}) is None
    deploys.request(store, "dev", "bob")
    assert deploys.pending_request(store, "dev", {"request": first["id"]})["by"] == "bob"


def test_forget_keeps_history_and_drops_an_old_request(store):
    deploys.save(store, "dev", {"after": "merge", "handled": "a" * 40, "good_sha": "b", "state": "ok"})
    deploys.request(store, "dev", "ann")
    deploys.forget(store, "dev")
    state = deploys.load(store, "dev")
    assert state["after"] is None and state["good_sha"] == "b" and deploys.pending_request(store, "dev", state) is None


def test_broken_json_counts_as_nothing(store):
    store.set("deploy:dev", "{oops")
    store.set("deploy_envs", '{"a": 1}')
    assert deploys.load(store, "dev") == {} and deploys.known(store) == []


# ------------------------------------------------------------------ target
def test_due():
    merge, release = DeployEnv("d", "x", "merge"), DeployEnv("p", "x", "release")
    new, T = {"handled": "a"}, deploys.Target
    assert deploys.due(merge, new, T("b")) and not deploys.due(merge, new, T("a"))
    assert not deploys.due(DeployEnv("m", "x", "manual"), new, T("b"))
    assert not deploys.due(release, {"handled": ""}, T())
    assert deploys.due(release, {"handled": "", "handled_tag": ""}, T("b", "v0.1.0"))
    last = {"handled": "a", "handled_tag": "v0.10.0"}
    assert deploys.due(release, last, T("b", "v0.11.0"))
    assert not deploys.due(release, last, T("b", "v0.9.0"))  # v0.10.0 was deleted


def test_release_target(repo, tmp_path):
    assert deploys.release_target(repo) == deploys.Target()
    git("tag", "-a", "v0.9.0", "-m", "x", cwd=repo)
    git("commit", "-q", "--allow-empty", "-m", "more", cwd=repo)
    git("tag", "-a", "v0.10.0", "-m", "x", cwd=repo)
    git("tag", "vnext", cwd=repo)
    assert deploys.release_target(repo) == deploys.Target(git("rev-parse", "HEAD", cwd=repo), "v0.10.0")
    (tmp_path / "nowhere").mkdir()
    with pytest.raises(gitcore.GitError):  # never "no tag": the next tick would deploy an old release
        deploys.release_target(tmp_path / "nowhere")


def test_release_lock_busy(tmp_path):
    lock = ReleaseLock(tmp_path / "l", "me", 60)
    assert not lock.busy()
    lock.acquire()
    assert ReleaseLock(tmp_path / "l", "other", 60).busy()
    lock.release()
    assert not lock.busy()


# ------------------------------------------------------------------ folders and process
def test_folders_are_private_and_pruned(monkeypatch):
    monkeypatch.setattr(deploys, "KEEP_LOGS", 3)
    root = paths.deploys_dir("demo")
    made = [deploys.new_folder(root, "dev") for _ in range(5)]
    other = deploys.new_folder(root, "dev-2")
    assert sorted((root / "dev").iterdir()) == made[-3:] and other.is_dir()
    assert root.stat().st_mode & 0o777 == 0o700


def test_environment_has_no_secrets(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("KOI_TAG", "stale")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent")
    env = process.command_env("dev", "abc")
    assert (env["KOI_ENV"], env["KOI_SHA"], env["SSH_AUTH_SOCK"]) == ("dev", "abc", "/tmp/agent")
    assert "ANTHROPIC_API_KEY" not in env and "KOI_TAG" not in env
    assert process.command_env("prod", "abc", "v1.0.0")["KOI_TAG"] == "v1.0.0"


def test_exit_code_and_output(tmp_path):
    folder = tmp_path / "it's here"  # quoting
    process.start(folder, "deploy", "echo \"it's $KOI_ENV {x}\"; exit 3", tmp_path, process.command_env("dev", "abc"))
    assert wait_exit(folder, "deploy") == 3
    assert process.output_tail(folder, "deploy") == "it's dev {x}"


def test_health_is_repeated_until_it_passes_or_time_is_up(tmp_path, monkeypatch):
    monkeypatch.setattr(process, "HEALTH_EVERY_S", 1)
    env = process.command_env("dev", "abc")
    process.start(tmp_path / "a", "health", "echo try; test -e up || { touch up; false; }", tmp_path, env, repeat_s=20)
    assert wait_exit(tmp_path / "a", "health") == 0
    assert process.output_tail(tmp_path / "a", "health") == "try\ntry"
    process.start(tmp_path / "b", "health", "exit 7", tmp_path, env, repeat_s=1)
    assert wait_exit(tmp_path / "b", "health") == 7


def test_stop_ends_the_whole_group_even_when_it_ignores_sigterm(tmp_path, monkeypatch):
    monkeypatch.setattr(process, "STOP_WAIT_S", 0.3)
    process.start(tmp_path, "deploy", "trap '' TERM; sleep 60 & echo $! > child; wait; sleep 60", tmp_path,
                  process.command_env("dev", "abc"))
    end = time.monotonic() + 10
    while not (tmp_path / "child").exists() or not (tmp_path / "child").read_text().strip():
        assert time.monotonic() < end
        time.sleep(0.02)
    n = process.pid(tmp_path, "deploy")
    assert process.running(tmp_path, "deploy")
    process.stop(tmp_path, "deploy")
    assert not process.running(tmp_path, "deploy") and process.exit_code(tmp_path, "deploy") is None
    assert process._group_gone(n, 5)


def test_a_reused_pid_is_never_killed(tmp_path):
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        (tmp_path / "deploy.pid").write_text(str(other.pid))
        assert not process.running(tmp_path, "deploy")
        process.stop(tmp_path, "deploy")
        assert other.poll() is None
    finally:
        os.killpg(other.pid, signal.SIGKILL)
        other.wait()


# ------------------------------------------------------------------ one look at a command (T-521)
def look(folder, elapsed_s=0.0):
    return process.look(folder, "deploy", elapsed_s)


def test_look_follows_a_command_from_start_to_end(tmp_path):
    go = tmp_path / "go"
    process.start(tmp_path, "deploy", f"until [ -e {go} ]; do sleep 0.02; done; exit 3", tmp_path, process.host_env())
    seen = [look(tmp_path)]
    end = time.monotonic() + 15
    while seen[-1].state != "running":
        assert seen[-1] == ("starting", None) and time.monotonic() < end
        time.sleep(0.001)
        seen.append(look(tmp_path))
    assert look(tmp_path, 9999).state == "running"  # a time limit is the caller's business
    go.touch()
    wait_exit(tmp_path, "deploy")
    assert look(tmp_path) == look(tmp_path, 9999) == ("ended", 3)


@pytest.mark.parametrize("content", [None, "", "\n"])
def test_look_without_a_pid_is_starting_only_within_the_grace(tmp_path, content):
    if content is not None:
        (tmp_path / "deploy.pid").write_text(content)  # the shell creates the file before it writes the number
    assert look(tmp_path, process.START_GRACE_S - 1) == ("starting", None)
    assert look(tmp_path, process.START_GRACE_S) == ("gone", None)


def test_look_at_a_killed_command_is_gone_at_once(tmp_path):
    dead = subprocess.Popen(["true"])
    dead.wait()
    (tmp_path / "deploy.pid").write_text(str(dead.pid))
    assert look(tmp_path) == ("gone", None)


def test_look_at_the_pid_of_another_program_is_gone(tmp_path):
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        (tmp_path / "deploy.pid").write_text(str(other.pid))
        assert look(tmp_path) == ("gone", None)
    finally:
        os.killpg(other.pid, signal.SIGKILL)
        other.wait()


@pytest.mark.parametrize("pid", [None, 999999999])
def test_look_sees_an_exit_file_written_while_it_looks(tmp_path, monkeypatch, pid):
    def ends_now(folder, step):
        (folder / f"{step}.exit").write_text("0\n")
        return pid

    monkeypatch.setattr(process, "pid", ends_now)
    assert look(tmp_path, 9999) == ("ended", 0)


def test_look_reads_the_pid_once(tmp_path, monkeypatch):
    process.start(tmp_path, "deploy", "sleep 60", tmp_path, process.host_env())
    try:
        late_pid(monkeypatch, tmp_path, "deploy")
        assert look(tmp_path).state == "starting"
        assert look(tmp_path).state == "running"
    finally:
        process.stop(tmp_path, "deploy")


def test_output_tail_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_12345")
    process.log_path(tmp_path, "deploy").write_text("\n".join(f"line {i}" for i in range(50)) + "\nghp_12345 own-key\n")
    tail = process.output_tail(tmp_path, "deploy", ("own-key",))
    assert tail.endswith("*** ***") and len(tail.splitlines()) == 15
    assert process.output_tail(tmp_path, "health") == ""


def test_state_is_plain_json(store):
    deploys.save(store, "dev", {"state": "ok"})
    assert json.loads(store.get("deploy:dev")) == {"state": "ok"}
