"""One release at a time per project (T-338): the lock file, stale locks, concurrent releases."""

import datetime as dt
import json
import os
import subprocess
import sys
import threading

import pytest

from koi import release as rel, release_decide
from test_release import _dev_setup, make_engine
from test_engine import happy_agent


def _write(path, **kw):
    info = {"pid": os.getpid(), "host": __import__("socket").gethostname(), "by": "other", "token": "x",
            "started": dt.datetime.now(dt.timezone.utc).isoformat()}
    info.update(kw)
    path.write_text(json.dumps(info))


def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_lock_acquire_release(tmp_path):
    path = tmp_path / "s" / "release.lock"
    with rel.ReleaseLock(path, "cli", 600):
        assert path.is_file()
        with pytest.raises(rel.ReleaseBusy, match="already running"):
            rel.ReleaseLock(path, "auto", 600).acquire()
        assert path.is_file()  # the refused caller did not touch it
    assert not path.exists()


def test_live_pid_lock_is_busy_and_left_alone(tmp_path):
    path = tmp_path / "release.lock"
    _write(path)
    before = path.read_text()
    with pytest.raises(rel.ReleaseBusy):
        rel.ReleaseLock(path, "cli", 600).acquire()
    assert path.read_text() == before


def test_dead_pid_lock_is_cleared(tmp_path):
    path = tmp_path / "release.lock"
    _write(path, pid=_dead_pid())
    lock = rel.ReleaseLock(path, "cli", 600)
    with lock:
        assert "gone" in lock.stale_reason
        assert json.loads(path.read_text())["token"] == lock.token
    assert not path.exists()


def test_old_lock_is_cleared_even_with_live_pid(tmp_path):
    path = tmp_path / "release.lock"
    _write(path, started=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)).isoformat())
    lock = rel.ReleaseLock(path, "cli", 3600)
    with lock:
        assert "old" in lock.stale_reason


def test_never_deletes_someone_elses_lock(tmp_path):
    path = tmp_path / "release.lock"
    lock = rel.ReleaseLock(path, "cli", 600)
    lock.acquire()
    _write(path, token="theirs")
    lock.release()
    assert path.is_file()


def test_engine_second_release_refuses_while_first_runs(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path, "- Add f.py\n")
    cfg.commands.verify = "pytest"
    e = make_engine(cfg, happy_agent)
    started, go = threading.Event(), threading.Event()
    real = e.runner.run_command

    def slow(ws, c, to, name=None, cpus=None):
        started.set()
        assert go.wait(20)
        return real(ws, c, to, name, cpus)

    e.runner.run_command = slow
    out = {}
    t = threading.Thread(target=lambda: out.update(v=e.release()))
    t.start()
    assert started.wait(20)
    ws = [p for p in cfg.runs_dir.glob("release-*")]
    assert len(ws) == 1
    assert e.release_text() .startswith("release not started: a release is already running")
    assert ws[0].exists()  # the first release's workspace is untouched
    e.store.set("release_failed_at", None)
    go.set()
    t.join(30)
    assert out["v"] == "0.1.0"
    assert not cfg.release_lock_path.exists() and not list(cfg.runs_dir.glob("release-*"))
    assert "v0.1.0" in subprocess.run(["git", "tag"], cwd=remote, capture_output=True, text=True).stdout


def test_engine_stale_lock_cleared_and_removed_after_failure(cfg, tmp_path):
    _dev_setup(cfg, tmp_path, "- Add f.py\n")
    cfg.commands.verify = "pytest"
    _write(cfg.release_lock_path, pid=_dead_pid())
    e = make_engine(cfg, happy_agent)
    e.runner.run_command = lambda *a, **k: (1, "boom")
    assert e.release_text().startswith("release failed")
    assert any(ev["kind"] == "release_lock_stale" for ev in e.store.events(50))
    assert not cfg.release_lock_path.exists()


def test_auto_release_busy_is_waiting_not_failing(cfg, tmp_path, monkeypatch):
    _dev_setup(cfg, tmp_path, "- Add f.py\n")
    e = make_engine(cfg, happy_agent)
    cfg.git.release = "auto"
    monkeypatch.setattr(e, "_decide_release", lambda: (release_decide.Decision("release", "test"), False))
    monkeypatch.setattr(e, "_merges_in_flight", lambda: [])
    _write(cfg.release_lock_path)
    e.auto_release()
    assert e.store.get("release_failed_at") is None
    assert not [ev for ev in e.store.events(50) if ev["kind"] == "release_failed"]
