"""koi-kai in real Docker with a fake `claude` (T-451). Opt in: KOI_DOCKER_TESTS=1 on a Docker host.

Uses its own container, image and volume names, so a running kAI is not touched.
"""

import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from kai_helpers import SECRET, make_home, write
from koi.kai import container, mounts
from koi.kai.home import ensure_home

# read at import time: the hermetic fixture swaps HOME, and docker finds its context under the real one
DOCKER_CONFIG = os.environ.get("DOCKER_CONFIG") or str(Path.home() / ".docker")


def _docker_available() -> bool:
    if os.environ.get("KOI_DOCKER_TESTS") != "1" or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


pytestmark = [pytest.mark.docker,
              pytest.mark.skipif(not _docker_available(), reason="needs KOI_DOCKER_TESTS=1 and a Docker host")]


def docker(*args, env=None):
    return subprocess.run(["docker", *args], capture_output=True, text=True, env=env)


def wait_for(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.5)
    return False


@pytest.fixture
def kai(tmp_path, monkeypatch):
    name = f"koi-kai-test-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("DOCKER_CONFIG", DOCKER_CONFIG)
    monkeypatch.setenv("KOI_HOME", str(make_home(tmp_path)))
    monkeypatch.setattr(container, "_docker", docker)
    monkeypatch.setattr(container, "CONTAINER", name)
    monkeypatch.setattr(container, "RUN_VOLUME", name)
    layer = tmp_path / "layer"
    write(layer / "claude", '#!/bin/sh\necho "FAKE CLAUDE $*"\nexec sleep 600\n').chmod(0o755)
    write(layer / "Dockerfile", f"FROM {name}-base\nCOPY claude /usr/local/bin/claude\n")
    try:
        container.build("test", image=f"{name}-base")
        assert docker("build", "-t", name, str(layer)).returncode == 0
        ensure_home()
        container._empty_covers()
        yield name, tmp_path
    finally:
        docker("rm", "-f", name)
        docker("volume", "rm", "-f", name)
        docker("rmi", "-f", name, f"{name}-base")


def test_hidden_files_are_empty_and_repos_read_only(kai):
    name, base = kai
    home = base / "koi"
    plan = mounts.plan()
    args = container.run_args(plan, "test", str(home), "CLAUDE_CODE_OAUTH_TOKEN", "opus", os.getuid(), os.getgid(),
                              image=name)
    p = docker(*args, env={**os.environ, "CLAUDE_CODE_OAUTH_TOKEN": "fake"})
    assert p.returncode == 0, p.stderr

    def sh(command):
        return docker("exec", name, "sh", "-c", command)

    assert wait_for(lambda: "FAKE CLAUDE --model opus" in sh("tmux capture-pane -p -t kai").stdout), \
        docker("logs", name).stderr
    assert wait_for(lambda: sh("test -S /run/koi-kai/term.sock").returncode == 0)
    assert sh("stat -c %a /run/koi-kai/term.sock").stdout.strip() == "600"
    assert len(plan.hidden) == 7
    for path in plan.hidden:
        seen = sh(f"cat '{path}'")
        assert (seen.returncode, seen.stdout) == (0, "")
        assert sh(f"echo x > '{path}'").returncode != 0
    assert SECRET not in sh(f"cat {home}/config/*.env {home}/config/projects/*.env").stdout
    assert sh(f"touch {base}/code/a/new").returncode != 0
    assert sh(f"touch {home}/ok && ls /opt/koi/docs/kai.md && koi -h && touch /run/koi-kai/x").returncode == 0
    assert sh("ls /var/run/docker.sock").returncode != 0

    container.new_window("shop", "set up $(touch /tmp/pwned) 'x' \";\" now;")  # `koi init`
    assert wait_for(lambda: "FAKE CLAUDE --model opus set up $(touch /tmp/pwned) 'x' \";\" now"
                    in sh("tmux capture-pane -p -t kai").stdout)
    assert sh("tmux display -p -t kai '#W'").stdout == "shop\n" and sh("ls /tmp/pwned").returncode != 0

    write(home / "config/projects/new.env")  # the guard ends the container
    assert wait_for(lambda: docker("inspect", "-f", "{{.State.Running}}", name).stdout.strip() == "false")
    assert SECRET not in docker("logs", name).stderr
