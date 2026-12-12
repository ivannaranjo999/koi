from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from koi import jobs, lifecycle
from koi.runners import docker as docker_runner
from tests.test_engine import make_engine

OLD = "old|0"
NEW = f"{docker_runner.agent_image_hash()}|1"


def fake_docker(label, calls, up=True):
    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ["docker", "info"]:
            return SimpleNamespace(returncode=0 if up else 1, stdout="")
        if cmd[:3] == ["docker", "image", "inspect"]:
            if label is None:
                return SimpleNamespace(returncode=1, stdout="")
            fmt = cmd[4]
            return SimpleNamespace(returncode=0, stdout=label if "|" in fmt else label.split("|")[1])
        return SimpleNamespace(returncode=0, stdout="")
    return run


@pytest.fixture(autouse=True)
def _clear():
    lifecycle._IMAGE_CACHE.clear()


def test_stale_builds_temp_tag_then_retags():
    calls, built = [], []
    out = lifecycle.rebuild_stale_image("koi-agent:latest", fake_docker("old|0", calls),
                                        lambda tag, browser: built.append((tag, browser)) or 0)
    assert built == [("koi-agent:latest-new", False)]  # browser choice kept
    assert ["docker", "tag", "koi-agent:latest-new", "koi-agent:latest"] in calls
    assert "rebuilt" in out


def test_failed_build_keeps_old_tag():
    calls = []
    with pytest.raises(RuntimeError):
        lifecycle.rebuild_stale_image("koi-agent:latest", fake_docker(OLD, calls), lambda t, b: 1)
    assert not any(c[:2] == ["docker", "tag"] for c in calls)


def test_current_or_no_docker_is_noop():
    def boom(tag, browser):
        raise AssertionError("no build")
    assert "up to date" in lifecycle.rebuild_stale_image("x:latest", fake_docker(NEW, []), boom)
    assert "docker not available" in lifecycle.rebuild_stale_image("x:latest", fake_docker(OLD, [], up=False), boom)
    assert "not built" in lifecycle.rebuild_stale_image("x:latest", fake_docker(None, []), boom)


def test_missing_browser_label_builds_with_browser():
    built = []
    lifecycle.rebuild_stale_image("x:latest", fake_docker("old|", []), lambda t, b: built.append(b) or 0)
    assert built == [True]


def test_job_registered_idle():
    j = jobs.REGISTRY["image_rebuild"]
    assert j.when == "idle" and j.max_minutes == 30


def test_gate_holds_only_image_roles(cfg):
    e = make_engine(cfg, lambda role, spec: None)
    e.cfg.runner.kind = "docker"
    stale = lambda image: {"exists": True, "stale": True, "browser": True}
    fresh = lambda image: {"exists": True, "stale": False, "browser": True}
    assert e.image_rebuild_holds("uiux", image_state=stale)
    assert e.image_rebuild_holds("tester", image_state=stale)
    assert not e.image_rebuild_holds("programmer", image_state=stale)
    assert not e.image_rebuild_holds("tester", image_state=fresh)
    # a recent failed attempt: not due, so the role proceeds
    now = jobs.utcnow()
    jobs._save(e, "image_rebuild", {"last_run": jobs._iso(now), "last_ok": False})
    assert not e.image_rebuild_holds("tester", now=now + dt.timedelta(minutes=5), image_state=stale)
    assert e.image_rebuild_holds("tester", now=now + dt.timedelta(hours=2), image_state=stale)
    e.cfg.runner.kind = "local"
    assert not e.image_rebuild_holds("tester", image_state=stale)
