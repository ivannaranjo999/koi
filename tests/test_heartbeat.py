"""T-187: the dashboard must not say 'not running' while koi is busy in a long step."""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
from types import SimpleNamespace

from koi import config as config_mod, supervisor
from koi.web import server


def _write(sup_data: dict) -> None:
    p = supervisor.state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"supervisor": sup_data, "projects": {}}))


def _ago(s: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=s)).isoformat()


def test_read_state_fresh_stale_alive_dead():
    _write({"running": True, "pid": 999999999, "updated": _ago(1)})
    assert server.read_state()["supervisor"]["running"] is True
    _write({"running": True, "pid": os.getpid(), "updated": _ago(300), "activity": "running merge tests for T-1"})
    s = server.read_state()["supervisor"]
    assert s["running"] and s["busy"] and s["activity"].startswith("running merge")
    _write({"running": True, "pid": 999999999, "updated": _ago(300)})
    assert server.read_state()["supervisor"]["running"] is False
    _write({"running": True, "updated": _ago(300)})  # old file without pid
    assert server.read_state()["supervisor"]["running"] is False
    _write({"running": False, "pid": os.getpid(), "updated": _ago(300)})
    assert server.read_state()["supervisor"]["running"] is False


def test_read_state_missing_file():
    assert server.read_state()["supervisor"]["running"] is False


def test_heartbeat_advances_while_tick_blocks():
    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig(tick_seconds=0.01))
    sup.heartbeat_seconds = 0.02
    gate, entered = threading.Event(), threading.Event()

    def check_runs():
        entered.set()
        gate.wait(10)

    eng = SimpleNamespace(cfg=SimpleNamespace(name="p"), busy=None, check_runs=check_runs,
                          project_state=lambda: ("ok", ""), notify=lambda *a, **k: None)
    sup.engines = {"p": eng}
    sup.write_state()
    first = json.loads(supervisor.state_path().read_text())["supervisor"]["updated"]
    stop = threading.Event()
    hb = threading.Thread(target=sup._heartbeat, args=(stop,))
    tick = threading.Thread(target=sup._guard, args=(eng, eng.check_runs, "checking runs"))
    hb.start()
    tick.start()
    try:
        assert entered.wait(5)
        cur = {}
        for _ in range(200):
            cur = json.loads(supervisor.state_path().read_text())["supervisor"]
            if cur["updated"] != first:
                break
            stop.wait(0.02)
        assert tick.is_alive()  # the tick is still blocked
        assert cur["updated"] != first
        assert cur["activity"] == "checking runs (p)"
    finally:
        gate.set()
        stop.set()
        tick.join(5)
        hb.join(5)
    assert not hb.is_alive() and not tick.is_alive()


def test_touch_state_and_write_state_do_not_interleave():
    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig())
    sup.write_state()
    sup._state_lock.acquire()
    t = threading.Thread(target=sup.touch_state)
    t.start()
    t.join(0.2)
    assert t.is_alive()  # waits for the lock instead of racing a write_state
    sup._state_lock.release()
    t.join(5)
    assert not t.is_alive()


def test_heartbeat_never_revives_stopped_state():
    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig())
    sup.write_state(running=False)
    before = supervisor.state_path().read_text()
    sup.touch_state()
    assert supervisor.state_path().read_text() == before


def test_guard_sets_and_clears_activity():
    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig())
    seen = []
    e = SimpleNamespace(cfg=SimpleNamespace(name="p"), busy=None)
    sup._guard(e, lambda: seen.append(sup.current_activity()), "checking runs")
    assert seen == ["checking runs (p)"] and sup.activity is None
