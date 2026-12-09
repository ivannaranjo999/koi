import json
import re
import shlex
import subprocess
from pathlib import Path

import koi
from koi.config import RunnerConfig
from koi.runners import RunSpec, write_script
from koi.runners import docker as docker_mod
from koi.runners import local as local_mod

SENTINEL = "/home/someone-else"


def spec(tmp_path, secret_env=()):
    for d in ("ctx", "out", "home", "repo"):
        (tmp_path / d).mkdir(exist_ok=True)
    return RunSpec(1, "T-001", "programmer", "sonnet", tmp_path, ["Read"], 5, secret_env=list(secret_env))


def test_script_limits_settings_to_project(tmp_path):
    text = write_script(spec(tmp_path), "/work").read_text()
    assert "--setting-sources project" in text


def test_local_home_is_run_home(tmp_path, monkeypatch):
    seen = {}

    class P:
        pid = 1

    def popen(cmd, env, **kw):
        seen.update(env)
        return P()

    for k, v in {"HOME": SENTINEL, "CLAUDE_CONFIG_DIR": "/x", "XDG_CONFIG_HOME": "/y",
                 "ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "t"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(local_mod.subprocess, "Popen", popen)
    s = spec(tmp_path, ["CLAUDE_CODE_OAUTH_TOKEN"])
    local_mod.LocalRunner().start(s)
    assert seen["HOME"] == str(tmp_path / "home") != SENTINEL
    assert "CLAUDE_CONFIG_DIR" not in seen and "XDG_CONFIG_HOME" not in seen
    assert "ANTHROPIC_API_KEY" not in seen
    assert seen["CLAUDE_CODE_OAUTH_TOKEN"] == "t"
    assert SENTINEL not in (tmp_path / "ctx" / "run.sh").read_text()


def test_docker_home_is_run_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", SENTINEL)
    calls = []

    def run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(docker_mod.subprocess, "run", run)
    docker_mod.DockerRunner(RunnerConfig()).start(spec(tmp_path))
    args = calls[0]
    assert "HOME=/work/home" in args
    assert not any(SENTINEL in a for a in args)
    assert SENTINEL not in (tmp_path / "ctx" / "run.sh").read_text()


def test_dockerfile_pins_claude_code():
    text = (Path(koi.__file__).parent / "agent_image" / "Dockerfile").read_text()
    assert re.search(r"^ARG CLAUDE_CODE_VERSION=\d+\.\d+\.\d+$", text, re.M)
    assert "claude-code@${CLAUDE_CODE_VERSION}" in text


def test_script_disables_co_authored_by_trailer(tmp_path):
    text = write_script(spec(tmp_path), "/work").read_text()
    claude_line = next(line for line in text.splitlines() if line.startswith("claude "))
    args = shlex.split(claude_line)
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["attribution"]["commit"] == ""
    assert settings["attribution"]["pr"] == ""
    assert settings["includeCoAuthoredBy"] is False
    assert args.index("--settings") < args.index("--allowedTools")  # variadic flag must come after
