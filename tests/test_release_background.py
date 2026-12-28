"""The tests of an automatic release run beside the loop: koi goes on, only merges wait."""

import json
import threading
import time

import pytest

from koi import release as rel
from koi.background import Finished
from koi.release import ReleaseLock

from conftest import git, settle
from engine_helpers import happy_agent, make_engine
from test_release_lock import _dev_setup


@pytest.fixture
def testing(cfg, tmp_path, monkeypatch):
    """An engine whose release v0.1.0 is being tested; `go` lets the tests end with `result`."""
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    cfg.git.verify_command, cfg.git.release = "pytest", "auto"
    e = make_engine(cfg, happy_agent)
    e.go, e.result, e.told, e.remote_repo = threading.Event(), (0, "ok"), [], remote

    def command(*a, **k):
        e.go.wait(20)
        return e.result
    e.runner.run_command = command
    e.runner.stop_command = lambda name: (e.told.append(f"stop {name}"), e.go.set())
    monkeypatch.setattr(e, "notify", lambda text, *a, **k: e.told.append(text))
    monkeypatch.setattr(e, "_decide_release", lambda: (rel.Decision("release", "test"), False))
    e.auto_release()
    assert e._release_job["tag"] == "v0.1.0" and not git("tag", cwd=cfg.repo)
    yield e
    e.go.set()


def test_the_loop_goes_on_and_the_release_comes_out(testing, cfg):
    e = testing
    e.tick()
    e.tick()  # nothing waits for the tests, and no second release starts
    assert [j["key"] for j in e.background.running()] == ["release"]
    assert "testing the release v0.1.0" in e.project_state()[1]
    assert {"kind": "release", "ticket": None, "state": "testing v0.1.0"} in e.background_state()
    assert "release tests" in [r["doing"] for r in e.activities()]
    assert ReleaseLock(cfg.release_lock_path, "x", 6000).busy()
    e.go.set()
    settle(e)
    assert git("tag", cwd=cfg.repo).split() == ["v0.1.0"] and e._release_job is None
    assert not cfg.release_lock_path.exists() and not list(cfg.runs_dir.glob("release-*"))
    assert any("released v0.1.0" in t for t in e.told)


def test_merges_wait_for_the_release_and_a_restart_waits_too(testing):
    e = testing
    assert not e._merge_slot_free() and e.merges_under_test()
    e.go.set()
    settle(e)
    assert not e.merges_under_test()
    e.self_updated = False
    assert e._merge_slot_free()


@pytest.mark.parametrize("error", [None, OSError("no docker")])
def test_failed_tests_publish_nothing_and_are_told_once(testing, cfg, error):
    e = testing
    e.result = (1, "boom")
    e.go.set()
    if error:  # the command itself could not run
        while e.background.running():
            time.sleep(0.005)
        e.background.poll()
        e._release_tested(Finished("release", "", None, error=error))
    else:
        settle(e)
    assert not git("tag", cwd=cfg.repo) and not cfg.release_lock_path.exists()
    assert e.store.get("release_failed_at") and len([t for t in e.told if "did not happen" in t]) == 1
    assert not list(cfg.runs_dir.glob("release-*"))
    e.auto_release()  # inside the retry window
    assert e._release_job is None


def test_koi_stops_while_a_release_is_tested(testing, cfg):
    e = testing
    e.stop_background()
    assert "stop release" in e.told and e._release_job is None
    assert not cfg.release_lock_path.exists() and not list(cfg.runs_dir.glob("release-*"))
    e.poll_background()
    assert not git("tag", cwd=cfg.repo)


def test_telegram_release_answers_at_once(testing, cfg):
    e = testing
    assert e.release_text(by="telegram", wait=False).startswith("release not started: a release is already running")
    e.result = (1, "boom")
    e.go.set()
    settle(e)
    e.go.clear()
    assert e.release_text(by="telegram", wait=False) == "testing v0.1.0; you get a message when it is out"
    e.go.set()
    settle(e)
    assert any("release failed: `pytest` failed" in t for t in e.told)


def test_kai_panel_says_what_koi_is_busy_with(tmp_path, monkeypatch):
    from koi.web import api_kai
    monkeypatch.setattr(api_kai, "socket_path", lambda: str(tmp_path / "kai.sock"))
    monkeypatch.setattr(api_kai.requests, "pending", lambda: True)
    state = {"supervisor": {"running": True, "activity": "updating in-flight branches (shop)"}}
    monkeypatch.setattr(api_kai.common, "read_state", lambda: json.loads(json.dumps(state)))
    assert api_kai.kai_view() == {"state": "starting", "message": "koi is busy (updating in-flight branches (shop)); kAI starts after that"}
    state["supervisor"]["activity"] = None
    assert api_kai.kai_view()["message"] == "starting kAI"
