"""The CPU limit as agents and commands see it inside a container."""

import os
import subprocess

import pytest

from koi import container_limits
from koi.config_sections import RunnerConfig


def _sh(script, **env):
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True,
                          env={"PATH": os.environ["PATH"], **env}).stdout.split()


@pytest.mark.parametrize("cpus,n", [("2", 2), ("1.5", 2), ("0.5", 1), ("", None), ("0", None), ("two", None),
                                    ("nan", None), ("inf", None)])
def test_cpu_count(cpus, n):
    assert container_limits.cpu_count(cpus) == n


def test_exports_set_the_limit_and_nproc_follows():
    script = container_limits.exports("2") + 'echo "$PYTEST_XDIST_AUTO_NUM_WORKERS" "$GOMAXPROCS"; nproc'
    assert _sh(script) == ["2", "2", "2"]


def test_a_value_the_project_sets_wins():
    script = container_limits.exports("2") + 'echo "$PYTEST_XDIST_AUTO_NUM_WORKERS"'
    assert _sh(script, PYTEST_XDIST_AUTO_NUM_WORKERS="5") == ["5"]  # e.g. ENV in the project's image


def test_no_limit_no_lines():
    assert container_limits.exports("0") == "" and container_limits.prompt_line(RunnerConfig(cpus="", memory="")) == ""


def test_prompt_line_only_for_docker():
    assert "at most 2 CPUs and 4g of memory" in container_limits.prompt_line(RunnerConfig(cpus="2", memory="4g"))
    assert container_limits.prompt_line(RunnerConfig(kind="local")) == ""
