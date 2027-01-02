import json
import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest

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
    assert settings["showThinkingSummaries"] is True  # else thinking blocks arrive empty (T-394)
    assert args.index("--settings") < args.index("--allowedTools")  # variadic flag must come after


def _docker_verify_argv(tmp_path, monkeypatch, command):
    calls = []

    def run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(docker_mod.subprocess, "run", run)
    docker_mod.DockerRunner(RunnerConfig()).run_command(tmp_path, command, 60, name="x")
    return next(c for c in calls if c[1] == "run")  # after the lookup of leftovers


# `commands.verify` of a project: the command of today, and the one koi told people to set up to v0.14.20.
CI_CHECKS = ("koi run ci-check", "koi system ci-check")


@pytest.mark.parametrize("command", CI_CHECKS)
def test_docker_ci_check_mounts_koi_readonly(tmp_path, monkeypatch, command):
    args = _docker_verify_argv(tmp_path, monkeypatch, f"{command} --ref HEAD")
    pkg = Path(koi.__file__).resolve().parent
    assert f"{pkg}:/opt/koi-src/koi:ro" in args
    assert "PYTHONPATH=/opt/koi-src" in args
    assert args[-3:-1] == ["bash", "-lc"] and args[-1].splitlines()[-1] == "python3 -m koi.ci_parity --ref HEAD"
    assert args.index("PYTHONPATH=/opt/koi-src") < args.index(RunnerConfig().image)
    assert not any("TOKEN" in a or "API_KEY" in a for a in args)


def test_docker_other_commands_unchanged(tmp_path, monkeypatch):
    args = _docker_verify_argv(tmp_path, monkeypatch, "make test")
    assert args[-3:-1] == ["bash", "-lc"] and args[-1].splitlines()[-1] == "make test"
    assert not any("koi-src" in a for a in args)
    for other in ("koi run ci-checker", "koi ci-check", "koi run image", "echo koi run ci-check", "koi run job ci-check", "koi -h ci-check"):
        assert docker_mod._container_command(other) == (other, [])
    assert docker_mod._container_command("koi run ci-check")[0] == "python3 -m koi.ci_parity"
    assert docker_mod._container_command("  koi  run ci-check --cpus 2 ")[0] == "python3 -m koi.ci_parity --cpus 2"


@pytest.mark.parametrize("command", CI_CHECKS)
def test_local_ci_check_always_runs_this_koi(monkeypatch, tmp_path, command):
    """Also with a `koi` on PATH, which may be another version and not know the command of the project."""
    import sys

    shim = tmp_path / "koi"
    shim.write_text("#!/bin/sh\nexit 9\n")
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert local_mod._local_command(f"{command} --ref X") == f"{shlex.quote(sys.executable)} -P -m koi.ci_parity --ref X"
    assert local_mod._local_command("make test") == "make test"
    (tmp_path / "json.py").write_text("raise SystemExit('a file of the repository was imported')\n")
    # Absolute: the check starts in tmp_path, where the `PYTHONPATH=src` of a test run finds no koi.
    monkeypatch.setenv("PYTHONPATH", str(Path(koi.__file__).resolve().parent.parent))
    code, out = local_mod.LocalRunner().run_command(tmp_path, f"{command} -h", 60, name="x")
    assert code == 0 and "usage: koi run ci-check" in out
