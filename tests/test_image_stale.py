import subprocess
from types import SimpleNamespace

from koi import lifecycle
from koi.runners import docker as docker_runner


def _run_with(stdout, rc=0, calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        return SimpleNamespace(returncode=rc, stdout=stdout)
    return run


def setup_function(_):
    lifecycle._IMAGE_CACHE.clear()


def test_current_with_browser():
    st = lifecycle.image_state("x", _run_with(f"{docker_runner.agent_image_hash()}|1\n"))
    assert st == {"exists": True, "stale": False, "browser": True}


def test_stale():
    st = lifecycle.image_state("x", _run_with("old|0"))
    assert st["exists"] and st["stale"] and not st["browser"]


def test_old_image_without_browser_label():
    st = lifecycle.image_state("x", _run_with(f"{docker_runner.agent_image_hash()}|"))
    assert st == {"exists": True, "stale": False, "browser": False}


def test_missing_image_and_no_docker():
    assert lifecycle.image_state("a", _run_with("", rc=1)) == {"exists": False, "stale": False, "browser": False}

    def boom(cmd, **kw):
        raise FileNotFoundError("docker")
    assert lifecycle.image_state("b", boom)["exists"] is False


def test_cache():
    calls = []
    t = [0.0]
    run = _run_with("old|1", calls=calls)
    lifecycle.image_state("x", run, now=lambda: t[0])
    lifecycle.image_state("x", run, now=lambda: t[0] + 30)
    assert len(calls) == 1
    lifecycle.image_state("x", run, now=lambda: t[0] + 61)
    assert len(calls) == 2


def test_build_sets_labels(monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess, "call", lambda cmd: seen.append(cmd) or 0)
    docker_runner.build_image("t", browser=False)
    assert f"koi.code={docker_runner.agent_image_hash()}" in seen[0] and "koi.browser=0" in seen[0]
