from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

from koi.config import Config
from koi.runners import OUTPUT_TAIL, RunState
from koi.workflow import preset

_connect = sqlite3.connect


def _connect_without_disk_wait(*args, **kwargs):
    """`sqlite3.connect` for tests: a commit does not wait until the data is on disk. Nearly all test time was that
    wait, and no test needs a database that survives a power cut. koi itself keeps SQLite's safe default."""
    db = _connect(*args, **kwargs)
    try:
        db.execute("PRAGMA synchronous=OFF")
    except sqlite3.DatabaseError:  # not a database or locked: the test meets that at its own statement
        pass
    return db


sqlite3.connect = _connect_without_disk_wait  # on import, so fixtures of every scope get it too


@pytest.fixture(autouse=True)
def hermetic_env(tmp_path_factory, monkeypatch):
    """Isolate tests from the developer machine: no global git config/identity, no ~/.koi."""
    import os

    from koi import config_secrets

    saved_env = dict(os.environ)  # .env loading writes into os.environ directly
    home = tmp_path_factory.mktemp("home")
    for key in config_secrets.SECRET_NAMES:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config_secrets, "_from_files", {})
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("KOI_HOME", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "koi-test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "koi-test@example.invalid")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()  # restore TZ before re-reading it
    os.environ.clear()
    os.environ.update(saved_env)
    time.tzset()


@pytest.fixture(autouse=True)
def no_real_release_model(monkeypatch):
    """The release check may ask the small model; tests never call the real `claude` (they inject a fake)."""
    from koi import release

    def refuse(*a, **k):
        raise RuntimeError("no real claude in tests")

    monkeypatch.setattr(release, "ask_model", refuse)


@pytest.fixture(autouse=True)
def no_real_tool_update(monkeypatch):
    """The weekly tool update asks the npm registry and builds images; its own tests pass fakes to `update`."""
    from koi import image_refresh, tool_update, tool_versions

    monkeypatch.setattr(tool_update, "job", lambda engine, deadline: "no tool update in tests")
    monkeypatch.setattr(image_refresh, "job", lambda engine, deadline: "no image refresh in tests")
    monkeypatch.setattr(tool_versions, "fetch", lambda tool, timeout=0: None)


@pytest.fixture(autouse=True)
def no_real_git_host(monkeypatch):
    """Tests never ask GitHub for test results; `tests/test_ci_host.py` replaces this again."""
    from koi import ci_host

    def refuse(*a, **k):
        raise OSError("no git host in tests")

    monkeypatch.setattr(ci_host, "_open", refuse)


@pytest.fixture(autouse=True)
def no_real_kai_container(monkeypatch):
    """`koi down` removes the koi-kai container: tests must never reach the developer's own."""
    from koi.kai import container

    monkeypatch.setattr(container, "_docker",
                        lambda *args, env=None: subprocess.CompletedProcess(args, 1, "", "no docker in tests"))


@pytest.fixture(autouse=True)
def machine_free_detection(monkeypatch):
    """`koi init` detection must not depend on this machine: no AI CLIs, no Docker, no local AI server.

    Tests that want tools present pass their own `which`/`run` to `detect.detect`.
    """
    from koi import detect, first_tool

    real = detect.detect

    def no_docker_run(cmd, **kw):
        if cmd and cmd[0] == "docker":
            raise AssertionError("a test tried to run docker")
        return subprocess.run(cmd, **kw)

    def fake(repo, which=lambda name: None, run=no_docker_run):
        return real(repo, which, run)

    monkeypatch.setattr(detect, "detect", fake)

    def no_server(url):
        raise OSError("no local AI server in tests")

    monkeypatch.setattr(first_tool, "_which", lambda name: None)
    monkeypatch.setattr(first_tool, "_probe", no_server)


@pytest.fixture(autouse=True)
def no_real_agent_image(monkeypatch):
    """The builder waits while the agent image is stale: neither this machine's image nor the state an earlier test
    left in the process-wide cache (60 s) may hold a run. Tests about the image pass their own `run`."""
    from koi import agent_images, toolchain_image

    def no_docker(*a, **k):
        raise OSError("no docker in tests")

    real = agent_images.image_state
    monkeypatch.setattr(agent_images, "image_state", lambda image, run=no_docker, **kw: real(image, run, **kw))
    for cache in (agent_images._IMAGE_CACHE, agent_images._BROWSER_PROBE, agent_images._PROBE_FAILED_AT):
        cache.clear()
    real_versions = toolchain_image.installed
    monkeypatch.setattr(toolchain_image, "installed", lambda image, run=None: real_versions(image, run or no_docker))
    toolchain_image._CACHE.clear()


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path) -> Path:
    return make_repo(tmp_path)


def make_repo(folder: Path) -> Path:
    r = folder / "repo"
    r.mkdir()
    git("init", "-q", "-b", "main", cwd=r)
    git("config", "user.name", "t", cwd=r)
    git("config", "user.email", "t@t", cwd=r)
    (r / "README.md").write_text("hello\n")
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "init", cwd=r)
    return r


@pytest.fixture
def cfg(tmp_path, repo) -> Config:
    return make_config(tmp_path, repo)


@pytest.fixture
def project():
    """Makes a whole project (repository and config) in a folder, for tests that compare two."""
    return lambda folder: make_config(folder, make_repo(folder))


def make_config(folder: Path, repo: Path) -> Config:
    c = Config(name="test", repo=repo, dir=folder / "proj")
    c.dir.mkdir()
    c.git.push = False
    c.sweep.enabled = False  # sweeps are on by default; tests opt in
    c.jobs.disabled = ["tool_update", "image_refresh", "image_need", "run_cleanup", "home_cleanup", "backup"]  # due on a first tick, on a thread: the running list would depend on timing
    c.workflow = preset("default")  # tests about a planner of your own set `planner_roles()` themselves
    return c


@pytest.fixture
def manual_release(cfg):
    """For tests about merging and checks: the default automatic release would release their repo and verify again."""
    cfg.git.release = "manual"


class FakeTool:
    """A second executor (not Claude) for tests: registered under `name` while a test runs."""

    name = "fake"
    needs = None  # set in the fixture (executors.Needs)

    def script(self, spec, root):
        return "true\n"

    def finish(self, spec):
        return None

    def parse_usage(self, workdir):
        from koi import executors
        return executors.Usage(is_error=False, subtype="success")  # a clean run that costs nothing


@pytest.fixture
def fake_tool():
    from koi import executors
    tool = FakeTool()
    tool.needs = executors.Needs(binary="fake")
    executors.register(tool)
    yield tool
    executors._REGISTRY.pop(tool.name, None)


class FakeRunner:
    """Plays an agent: `script(role, spec)` writes outputs/commits in the run workdir synchronously."""

    kind = "fake"

    def __init__(self, script):
        self.script = script
        self.started = []
        self.verified = []

    def agent_root(self, spec):
        return str(spec.workdir)

    def start(self, spec):
        self.started.append((spec.role, spec.ticket_id))
        self.script(spec.role, spec)
        return f"fake:{spec.run_id}"

    def poll(self, handle, workdir):
        return RunState(False, 0)

    def stop(self, handle):
        pass

    def cleanup(self, handle):
        pass

    verify_result = (0, "ok")
    command_gate = None  # optional threading.Event: run_command waits for it (to make a command slow)

    def stop_command(self, name):
        self.stopped_commands = getattr(self, "stopped_commands", []) + [name]
        if self.command_gate is not None:
            self.command_gate.set()

    def run_command(self, repo, command, timeout_s, name=None, cpus=None, keep=OUTPUT_TAIL):
        self.verified.append(command)
        if self.command_gate is not None:
            self.command_gate.wait(10)
        code, output = self.verify_result(command) if callable(self.verify_result) else self.verify_result
        return code, output[-keep:]  # cut like the real runners


def settle(engine, timeout=10.0):
    """Wait for the engine's background jobs (merge verify) and let it finish them (one `poll_background`)."""
    import time
    end = time.monotonic() + timeout
    while engine.background.running() and time.monotonic() < end:
        time.sleep(0.005)
    time.sleep(0.01)
    engine.poll_background()


def write_result(spec, result: dict, handoff: str = "# handoff\nok\n", cost: float = 0.01, is_error=False, text="done"):
    out = spec.workdir / "out"
    (out / "result.json").write_text(json.dumps(result))
    (out / "exit_code").write_text("1" if is_error else "0")  # run.sh always writes this
    (out / "handoff.md").write_text(handoff)
    (out / "stream.jsonl").write_text(
        json.dumps({"type": "system", "subtype": "init", "session_id": "s1"}) + "\n"
        + json.dumps({"type": "result", "subtype": "success", "is_error": is_error, "total_cost_usd": cost,
                      "num_turns": 3, "result": text, "session_id": "s1",
                      "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100}}) + "\n")


@pytest.fixture(autouse=True)
def no_real_dashboard_container(monkeypatch):
    """`koi doctor` (runtime parity, run by the health scan on engine ticks) reads the koi-dash container: never docker."""
    from koi import dashboard

    monkeypatch.setattr(dashboard, "container_info", lambda: None)


@pytest.fixture
def cost_bias(cfg):
    """`models.quality_bias: cost`: the cheap routing and learning, for tests about escalation and learning."""
    from koi.config import _build_models

    cfg.models = _build_models({"quality_bias": "cost"})
    return cfg
