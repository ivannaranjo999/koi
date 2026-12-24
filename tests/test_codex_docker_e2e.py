"""The codex stages of test_codex_e2e.py in real agent containers. Opt in: KOI_DOCKER_TESTS=1 on a Docker host.

Builds the agent image with claude and codex, then puts the fake CLI in front of the real one in a test layer.
"""

import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from koi.config import RunnerConfig
from koi.runners.docker import DockerRunner, build_command

from codex_e2e_helpers import FAKE_DIR, assert_codex_run, codex_engine, planned, run_stage, seen_by_codex
from engine_helpers import FixedBudget

# read at import time: the hermetic fixture swaps HOME, and docker finds its context under the real one
DOCKER_CONFIG = os.environ.get("DOCKER_CONFIG") or str(Path.home() / ".docker")


def _docker_available() -> bool:
    if os.environ.get("KOI_DOCKER_TESTS") != "1" or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


pytestmark = [pytest.mark.docker,
              pytest.mark.skipif(not _docker_available(), reason="needs KOI_DOCKER_TESTS=1 and a Docker host")]


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    tag = f"koi-e2e-{uuid.uuid4().hex[:8]}"
    fake = f"{tag}-fake"
    layer = tmp_path_factory.mktemp("layer")
    shutil.copy(FAKE_DIR / "codex", layer / "codex")
    shutil.copy(FAKE_DIR.parent / "fake_agent.py", layer / "fake_agent.py")  # the fake imports it
    (layer / "codex").chmod(0o755)  # not `COPY --chmod`: that needs BuildKit, which koi does not require
    (layer / "Dockerfile").write_text(f"FROM {tag}\nCOPY codex fake_agent.py /usr/local/bin/\n")
    try:
        subprocess.run(build_command(tag, browser=False, tools=["claude", "codex"]), check=True)
        # the layer must win on PATH over the CLI the image installed
        subprocess.run(["docker", "build", "-t", fake, str(layer)], check=True)
        which = subprocess.run(["docker", "run", "--rm", fake, "bash", "-c", "command -v codex"],
                               check=True, capture_output=True, text=True).stdout.strip()
        assert which == "/usr/local/bin/codex"
        yield fake
    finally:
        subprocess.run(["docker", "rmi", "-f", fake, tag], capture_output=True)


@pytest.fixture
def runner(image, monkeypatch):
    monkeypatch.setenv("DOCKER_CONFIG", DOCKER_CONFIG)
    return DockerRunner(RunnerConfig(image=image))


def test_project_tool_codex_in_a_container(cfg, runner):
    cfg.tool = "codex"
    cfg.models.small = "gpt-test"
    e = codex_engine(cfg, runner)
    run = run_stage(e, planned(e).id, timeout=120)
    assert_codex_run(run)
    assert seen_by_codex(run)["model"] == "gpt-test"


def test_fallback_to_codex_in_a_container(cfg, runner):
    cfg.fallback_tool, cfg.fallback_stages = "codex", ["planned"]
    e = codex_engine(cfg, runner, FixedBudget(0))
    run = run_stage(e, planned(e).id, timeout=120)
    assert_codex_run(run)
    assert run["fallback"] == 1
