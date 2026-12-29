from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest

from koi import agent_images, jobs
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
    agent_images._IMAGE_CACHE.clear()


def test_stale_builds_temp_tag_then_retags():
    calls, built = [], []
    out = agent_images.rebuild_stale_image("koi-agent:latest", fake_docker("old|0", calls),
                                        lambda tag, browser: built.append((tag, browser)) or 0)
    assert built == [("koi-agent:latest-new", False)]  # browser choice kept
    assert ["docker", "tag", "koi-agent:latest-new", "koi-agent:latest"] in calls
    assert "rebuilt" in out


def test_rebuild_keeps_koi_tools_label():
    base = fake_docker("old|0", [])

    def run(cmd, **kw):
        if cmd[:3] == ["docker", "image", "inspect"] and "koi.tools" in cmd[4]:
            return SimpleNamespace(returncode=0, stdout="claude,codex")
        return base(cmd, **kw)
    built = []
    agent_images.rebuild_stale_image("koi-agent:latest", run,
                                  lambda tag, browser, tools=None: built.append((tag, browser, tools)) or 0)
    assert built == [("koi-agent:latest-new", False, ["claude", "codex"])]


def test_failed_build_keeps_old_tag():
    calls = []
    with pytest.raises(RuntimeError):
        agent_images.rebuild_stale_image("koi-agent:latest", fake_docker(OLD, calls), lambda t, b: 1)
    assert not any(c[:2] == ["docker", "tag"] for c in calls)


def test_current_or_no_docker_is_noop():
    def boom(tag, browser):
        raise AssertionError("no build")
    assert "up to date" in agent_images.rebuild_stale_image("x:latest", fake_docker(NEW, []), boom)
    assert "docker not available" in agent_images.rebuild_stale_image("x:latest", fake_docker(OLD, [], up=False), boom)
    assert "not built" in agent_images.rebuild_stale_image("x:latest", fake_docker(None, []), boom)


def test_missing_browser_label_builds_with_browser():
    built = []
    out = agent_images.rebuild_stale_image("x:latest", fake_docker("old|", []), lambda t, b: built.append(b) or 0)
    assert built == [True]  # the probe found koi-shot (fake docker run succeeds)
    assert out.endswith("rebuilt (with browser; stale)")  # code is stale too: the reason names it


def test_current_image_without_browser_label_is_rebuilt(monkeypatch):
    # code matches, label missing: rebuilt (so the label appears), browser choice taken from the probe
    agent_images._BROWSER_PROBE.clear()
    built, calls = [], []
    current = f"{docker_runner.agent_image_hash()}||sha256:z"

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ["docker", "run"]:
            return SimpleNamespace(returncode=1, stdout="")  # no koi-shot in this image
        return fake_docker(current, [])(cmd, **kw)
    out = agent_images.rebuild_stale_image("x:latest", run, lambda t, b: built.append((t, b)) or 0)
    assert built == [("x:latest-new", False)]
    assert ["docker", "tag", "x:latest-new", "x:latest"] in calls
    assert "rebuilt (without browser; no koi.browser label)" == out.split(": ", 1)[1]


def test_label_missing_and_probe_unanswered_keeps_the_image(monkeypatch):
    # the probe gave no answer (docker error): rebuilding would label the new image koi.browser=0 and lose koi-shot
    agent_images._BROWSER_PROBE.clear()
    agent_images._PROBE_FAILED_AT.clear()
    current = f"{docker_runner.agent_image_hash()}||sha256:y"
    stale = "old||sha256:y"
    for label in (current, stale):
        def run(cmd, **kw):
            if cmd[:2] == ["docker", "run"]:
                return SimpleNamespace(returncode=125, stdout="")
            return fake_docker(label, [])(cmd, **kw)

        def boom(tag, browser):
            raise AssertionError("no build when the probe gave no answer")
        with pytest.raises(RuntimeError, match="could not probe"):
            agent_images.rebuild_stale_image("x:latest", run, boom)
        agent_images._IMAGE_CACHE.clear()
        agent_images._PROBE_FAILED_AT.clear()


def test_labelled_current_image_is_left_alone():
    def boom(tag, browser):
        raise AssertionError("no build")
    assert agent_images.rebuild_stale_image("x:latest", fake_docker(NEW, []), boom).endswith("up to date")


def test_job_registered_idle():
    j = jobs.REGISTRY["image_rebuild"]
    assert j.when == "idle" and j.max_minutes == 30


def test_gate_holds_only_image_roles(cfg):
    e = make_engine(cfg, lambda role, spec: None)
    e.cfg.runner.kind = "docker"
    stale = lambda image: {"exists": True, "stale": True, "browser": True}
    fresh = lambda image: {"exists": True, "stale": False, "browser": True}
    assert e.image_rebuild_holds("uiux", image_state=stale)
    assert e.image_rebuild_holds("builder", image_state=stale)
    assert not e.image_rebuild_holds("programmer", image_state=stale)
    assert not e.image_rebuild_holds("builder", image_state=fresh)
    # no koi.browser label: the job rebuilds it too, so uiux and builder wait for it
    nolabel = lambda image: {"exists": True, "stale": False, "browser": False, "label_missing": True}
    assert e.image_rebuild_holds("builder", image_state=nolabel)
    # a recent failed attempt: not due, so the role proceeds
    now = jobs.utcnow()
    jobs._save(e, "image_rebuild", {"last_run": jobs._iso(now), "last_ok": False})
    assert not e.image_rebuild_holds("builder", now=now + dt.timedelta(minutes=5), image_state=stale)
    assert e.image_rebuild_holds("builder", now=now + dt.timedelta(hours=2), image_state=stale)
    e.cfg.runner.kind = "local"
    assert not e.image_rebuild_holds("builder", image_state=stale)
