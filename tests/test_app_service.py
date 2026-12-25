"""`runner.app_command`: the app is started inside the agent container before the agent (T-423)."""
import os
import socket
import subprocess
import time

import pytest

from koi import executors, prompts
from koi.config import RunnerConfig
from koi.runners import RunSpec, app, write_script
from koi.runners import docker as docker_mod
from engine_helpers import happy_agent, make_engine


def make_spec(tmp_path, **kw):
    for sub in ("repo", "ctx", "out", "home"):
        (tmp_path / sub).mkdir(exist_ok=True)
    kw.setdefault("tool", "claude")
    return RunSpec(run_id=1, ticket_id="T-001", role="programmer", model="m", workdir=tmp_path,
                   tools=["Bash"], max_turns=5, **kw)


def test_without_app_command_the_script_is_unchanged(tmp_path):
    spec = make_spec(tmp_path)
    plain = write_script(spec, "/work").read_text()
    assert write_script(spec, "/work", start_app=True).read_text() == plain
    assert "app.log" not in plain


def test_script_starts_waits_and_stops_the_app(tmp_path):
    spec = make_spec(tmp_path, app_command="npm start", app_url="http://localhost:3000",
                     secret_env=["CLAUDE_CODE_OAUTH_TOKEN"])
    text = write_script(spec, "/work", start_app=True).read_text()
    agent = text.index(executors.get("claude").script(spec, "/work"))
    start = text.index("env -u CLAUDE_CODE_OAUTH_TOKEN nohup bash -lc 'npm start' > /work/ctx/app.log 2>&1")
    assert start < text.index("until curl") < agent
    assert "trap koi_stop_app EXIT" in text
    # the local runner asks for no app
    assert "npm start" not in write_script(spec, "/work").read_text()


@pytest.mark.parametrize("kind,tool,expected,skipped", [
    ("docker", "claude", ("serve", "http://localhost:1"), False),
    ("docker", "command", ("", ""), False),
    ("local", "claude", ("", ""), True),
])
def test_for_run(kind, tool, expected, skipped):
    seen = []
    cfg = RunnerConfig(kind=kind, app_command="serve", app_url="http://localhost:1")
    assert app.for_run(cfg, tool, lambda k, m: seen.append((k, m))) == expected
    assert bool(seen) is skipped
    if skipped:
        assert "needs the docker runner" in seen[0][1]


def test_docker_argv_publishes_nothing(tmp_path, monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(docker_mod.subprocess, "run", run)
    spec = make_spec(tmp_path, app_command="serve", app_url="http://localhost:3000")
    docker_mod.DockerRunner(RunnerConfig()).start(spec)
    argv = calls[0]
    assert not {"-p", "-P", "--publish", "--publish-all", "--network", "--net"} & set(argv)
    assert not any(a.startswith(("--publish", "--network=", "--net=")) for a in argv)
    assert "serve" in (tmp_path / "ctx" / "run.sh").read_text()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def alive(pid):
    """A killed orphan stays a zombie where nothing reaps it (some containers); that is not running."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:  # no /proc (macOS), or gone since the signal
        return not os.path.isdir("/proc")


def test_generated_script_serves_the_app_while_the_agent_runs(tmp_path, monkeypatch):
    port = free_port()
    url = f"http://127.0.0.1:{port}/"
    pidfile = tmp_path / "app.pid"
    spec = make_spec(tmp_path, app_url=url, secret_env=["KOI_TEST_SECRET"],
                     app_command=f'echo "secret=[$KOI_TEST_SECRET]"; python3 -m http.server {port} --bind 127.0.0.1 '
                                 f"& echo $! > {pidfile}; wait")

    class Agent:  # stands in for the real CLI: it asks the app for a page
        @staticmethod
        def script(spec, root):
            return f"curl -sf --noproxy '*' -o /dev/null {url}\n"

    monkeypatch.setattr(executors, "get", lambda name: Agent)
    path = write_script(spec, str(tmp_path), start_app=True)
    subprocess.run(["bash", str(path)], timeout=90, capture_output=True,
                   env={**os.environ, "KOI_TEST_SECRET": "hunter2", "HOME": str(tmp_path / "home")})
    assert (tmp_path / "out" / "exit_code").read_text().strip() == "0"
    assert "secret=[]" in (tmp_path / "ctx" / "app.log").read_text()
    pid = int(pidfile.read_text())
    for _ in range(50):
        if not alive(pid):
            break
        time.sleep(0.1)
    assert not alive(pid)


def test_an_app_that_exits_does_not_hold_the_agent(tmp_path, monkeypatch):
    spec = make_spec(tmp_path, app_command="exit 3", app_url=f"http://127.0.0.1:{free_port()}/")

    class Agent:
        @staticmethod
        def script(spec, root):
            return "true\n"

    monkeypatch.setattr(executors, "get", lambda name: Agent)
    path = write_script(spec, str(tmp_path), start_app=True)
    started = time.monotonic()
    subprocess.run(["bash", str(path)], timeout=90, capture_output=True)
    assert time.monotonic() - started < 30
    assert (tmp_path / "out" / "exit_code").read_text().strip() == "0"
    assert "did not answer" in (tmp_path / "ctx" / "app.log").read_text()


@pytest.mark.parametrize("kind", ["docker", "local"])
def test_engine_sets_spec_and_prompt(cfg, kind):
    cfg.runner.kind = kind
    cfg.runner.app_command = "serve"
    cfg.runner.app_url = "http://localhost:3000"
    seen = {}

    def agent(role, spec):
        seen.setdefault("spec", spec)
        seen.setdefault("prompt", (spec.workdir / "ctx" / "prompt.md").read_text())
        happy_agent(role, spec)

    engine = make_engine(cfg, agent)
    engine.board.create("thing", body="do it")
    engine.tick()
    started = kind == "docker"
    assert seen["spec"].app_command == ("serve" if started else "")
    assert ("The app runs at http://localhost:3000 (log: " in seen["prompt"]) is started
    assert bool(engine.store.events_of_kind("app_skipped")) is not started


def test_prompt_without_app_url():
    text = prompts.user_prompt("programmer", "T-001", "/work", [], False, "b", False, app_url="")
    assert "The app was started (log: /work/ctx/app.log)" in text
