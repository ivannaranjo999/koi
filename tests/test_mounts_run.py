"""Data mounts wiring: run folder, ctx/data.md, events, docker argv, local links (T-419)."""
import subprocess

import pytest

from koi import mounts, prompts
from koi.config import RunnerConfig
from koi.runners import RunSpec
from koi.runners import docker as docker_mod
from koi.runners import local as local_mod
from engine_helpers import happy_agent, make_engine


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "realdata"
    d.mkdir()
    for name in ("snap.txt", "ro.txt", "rw.txt"):
        (d / name).write_text(name)
    return d


def run_once(cfg):
    seen = {}

    def script(role, spec):
        seen.setdefault("spec", spec)
        seen.setdefault("prompt", (spec.workdir / "ctx" / "prompt.md").read_text())
        happy_agent(role, spec)

    engine = make_engine(cfg, script)
    engine.board.create("thing", body="do it")
    engine.tick()
    return engine, seen


def events(engine, kind):
    return [r["message"] for r in engine.store.events_of_kind(kind)]


def test_copies_listing_events_and_binds(cfg, data):
    cfg.runner.mounts = [str(data / "snap.txt"), {"path": str(data / "ro.txt"), "mode": "ro"},
                         {"path": str(data / "rw.txt"), "mode": "rw"}, str(data / "gone")]
    cfg.runner.mounts_rw = True
    engine, seen = run_once(cfg)
    spec = seen["spec"]
    root = str(spec.workdir)
    assert (spec.workdir / "data" / "snap.txt").read_text() == "snap.txt"
    assert spec.mounts == [(str(data / "ro.txt"), f"{root}/data/ro.txt", True),
                           (str(data / "rw.txt"), f"{root}/data/rw.txt", False)]
    listing = (spec.workdir / "ctx" / "data.md").read_text()
    for name in ("snap.txt", "ro.txt", "rw.txt"):
        assert f"{root}/data/{name}" in listing
    assert "gone | (not available)" in listing
    assert len(events(engine, "mount_copy")) == 3
    assert "missing" in events(engine, "mount_error")[0]
    assert "ctx/data.md (some paths are the originals" in seen["prompt"]


@pytest.mark.parametrize("configured", [None, []])
def test_no_mounts_changes_nothing(cfg, configured):
    cfg.runner.mounts = configured
    engine, seen = run_once(cfg)
    assert seen["spec"].mounts == []
    assert not (seen["spec"].workdir / "ctx" / "data.md").exists()
    assert not (seen["spec"].workdir / "data").exists()
    assert "data.md" not in seen["prompt"]
    assert not events(engine, "mount_copy")


def test_one_failing_path_does_not_stop_the_run(cfg, data, monkeypatch):
    real = mounts.prepare

    def prepare(workdir, clone, items, runner):
        if items[0].name == "snap.txt":
            raise OSError("boom")
        return real(workdir, clone, items, runner)

    monkeypatch.setattr(mounts, "prepare", prepare)
    cfg.runner.mounts = [str(data / "snap.txt"), {"path": str(data / "ro.txt"), "mode": "ro"}]
    engine, seen = run_once(cfg)
    assert [m[0] for m in seen["spec"].mounts] == [str(data / "ro.txt")]
    assert "boom" in events(engine, "mount_error")[0]


def test_command_stage_gets_no_mounts(cfg, data, monkeypatch):
    called = []
    monkeypatch.setattr(mounts, "for_run", lambda *a: called.append(a))
    engine = make_engine(cfg, lambda role, spec: None)
    t = engine.board.create("thing", body="do it")
    engine.start_run(engine.board.get(t.id), "programmer", tool_override="command")
    assert not called


def test_snapshot_line_in_prompt():
    text = prompts.user_prompt("tester", "T-1", "/work", [], False, None, False, has_data=True)
    assert "/work/ctx/data.md (copies; changes never reach the original)" in text


def spec(tmp_path, **kw):
    for d in ("ctx", "out", "home", "repo"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    return RunSpec(1, "T-001", "programmer", "sonnet", tmp_path, ["Read"], 5, **kw)


def docker_argv(monkeypatch, s):
    seen = []

    def run(args, **kw):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(docker_mod.subprocess, "run", run)
    docker_mod.DockerRunner(RunnerConfig()).start(s)
    return seen[0]


def test_docker_binds_and_refuses_secrets(tmp_path, data, monkeypatch):
    work = tmp_path / "work"
    plain = docker_argv(monkeypatch, spec(work))
    secret = tmp_path / "x" / ".env"
    secret.parent.mkdir()
    secret.write_text("A=1")
    argv = docker_argv(monkeypatch, spec(work, mounts=[
        (str(data / "ro.txt"), "/work/data/ro.txt", True),
        (str(data), "/work/data/dir", False),
        (str(secret), "/work/data/.env", True),
    ]))
    assert f"{data / 'ro.txt'}:/work/data/ro.txt:ro" in argv
    assert f"{data}:/work/data/dir" in argv
    assert not any(str(secret) in a for a in argv)
    assert len(argv) == len(plain) + 4
    assert (work / "data" / "ro.txt").is_file() and (work / "data" / "dir").is_dir()


def test_local_runner_links(tmp_path, data, monkeypatch):
    class P:
        pid = 1

    monkeypatch.setattr(local_mod.subprocess, "Popen", lambda *a, **k: P())
    work = tmp_path / "work"
    s = spec(work, mounts=[(str(data / "ro.txt"), f"{work}/data/ro.txt", True)])
    local_mod.LocalRunner().start(s)
    link = work / "data" / "ro.txt"
    assert link.is_symlink() and link.resolve() == (data / "ro.txt").resolve()


def test_local_listing_says_read_only_is_not_enforced(cfg, data, tmp_path):
    cfg.runner.kind = "local"
    cfg.runner.mounts = [{"path": str(data / "ro.txt"), "mode": "ro"}]
    work = tmp_path / "w"
    (work / "repo").mkdir(parents=True)
    _, has = mounts.for_run(cfg, work, str(work), lambda *a: None)
    assert has and "read-only is not enforced" in (work / "ctx" / "data.md").read_text()


@pytest.fixture
def folder(data):
    """A directory mount with a read-only subfolder, which `cp -a` keeps read-only."""
    sub = data / "set" / "locked"
    sub.mkdir(parents=True)
    (sub / "a.txt").write_text("a")
    sub.chmod(0o500)
    yield data / "set"
    sub.chmod(0o700)


@pytest.mark.parametrize("kind", ["docker", "local"])
def test_copies_are_deleted_after_the_run(cfg, data, folder, kind):
    cfg.runner.kind = kind
    cfg.runner.mounts_rw = True
    cfg.runner.mounts = [str(data / "snap.txt"), str(folder), {"path": str(data / "ro.txt"), "mode": "ro"},
                         {"path": str(data / "rw.txt"), "mode": "rw"}]
    seen = {}

    def script(role, spec):
        seen.setdefault("work", spec.workdir)
        assert (spec.workdir / "data" / "set" / "locked" / "a.txt").is_file()
        if kind == "local":  # what the local runner does with ro/rw entries
            local_mod.LocalRunner._link_data(spec)
            assert (spec.workdir / "data" / "rw.txt").is_symlink()
        happy_agent(role, spec)

    engine = make_engine(cfg, script)
    engine.board.create("thing", body="do it")
    engine.tick()
    engine.tick()
    assert seen["work"].is_dir() and not (seen["work"] / "data").exists()
    for name in ("snap.txt", "ro.txt", "rw.txt"):
        assert (data / name).read_text() == name
    assert (folder / "locked" / "a.txt").read_text() == "a"


def test_a_run_that_fails_to_start_leaves_no_copies(cfg, data, monkeypatch):
    (cfg.repo / "local.db.txt").write_text("in the repo, not tracked")
    cfg.runner.mounts = [str(data / "snap.txt"), "local.db.txt"]
    engine = make_engine(cfg, happy_agent)
    seen = []

    def start(spec):
        assert (spec.workdir / "data" / "snap.txt").is_file() and (spec.workdir / "repo" / "local.db.txt").is_file()
        seen.append(spec.workdir)
        raise RuntimeError("docker is down")

    monkeypatch.setattr(engine.runner, "start", start)
    t = engine.board.create("thing", body="do it")
    with pytest.raises(RuntimeError):
        engine.start_run(engine.board.get(t.id), "programmer")
    assert not (seen[0] / "data").exists() and not (seen[0] / "repo").exists()
    assert (data / "snap.txt").is_file() and (cfg.repo / "local.db.txt").is_file()


def test_a_path_that_cannot_be_linked_is_skipped(tmp_path, data):
    work = tmp_path / "work"
    (work / "data" / "ro.txt").mkdir(parents=True)  # in the way of the link
    s = spec(work, mounts=[(str(data / "ro.txt"), f"{work}/data/ro.txt", True),
                           (str(data / "rw.txt"), f"{work}/data/rw.txt", False)])
    local_mod.LocalRunner._link_data(s)
    assert (work / "data" / "rw.txt").is_symlink()
