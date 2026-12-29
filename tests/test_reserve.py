"""The share of the usage kept for the person is kept from running agents too (`koi.reserve`)."""

import pytest

from koi import speed
from koi.runners import RunState

from engine_helpers import make_engine
from test_usage_reset import SESSION_END, World


@pytest.fixture
def busy(cfg, tmp_path):
    """One agent runs and takes the only slot; the line is at 90%."""
    cfg.billing.max_parallel = 1
    world = World(cfg, tmp_path, session=5, week=1)
    e = make_engine(cfg, lambda role, spec: None)
    e.stopped = []
    e.runner.poll = lambda handle, workdir: RunState(True, None)
    e.runner.stop = e.stopped.append
    e.set_budget(world.budget)
    sup = e._solo_supervisor()
    tid = e.board.create("Work").id
    sup.tick_engines()
    assert len(e.store.active_runs()) == 1
    return world, e, sup, tid


def told(e, text):
    return [r for r in e.store.db.execute("SELECT message FROM events") if text in r[0]]


def test_slowing_down_is_said_while_every_slot_is_busy(busy):
    world, e, sup, tid = busy
    world.said = (75, 1)  # 50% of the session passed: 1 agent; that one runs already
    world.budget._cached_at = 0
    sup.tick_engines()
    assert sup.last_gate_info["cause"] == "session_pace" and not e.stopped
    world.said = (85, 1)  # more than 30 ahead: the running one may finish
    world.budget._cached_at = 0
    sup.tick_engines()
    info = speed.speed_info(sup.last_gate_info, running=1, mx=1)
    assert sup.last_gate_info["allowed"] == 0 and "running agent finishes, then koi waits" in info["detail"]
    assert not e.stopped and len(e.store.active_runs()) == 1


def test_running_agents_stop_at_the_line(busy):
    world, e, sup, tid = busy
    world.said = (91, 1)
    world.budget._cached_at = 0
    sup.tick_engines()
    assert len(e.stopped) == 1 and not e.store.active_runs()
    run, t = e.store.runs(tid)[0], e.board.get(tid)
    assert (run["status"], run["outcome"]) == ("interrupted", "stopped") and not int(t.meta.get("attempts") or 0)
    assert e.usage_paused() and abs((e.paused_until() - SESSION_END).total_seconds()) < 90
    assert len(told(e, "Stopped 1 agent: session 91% used")) == 1
    sup.tick_engines()
    assert len(e.stopped) == 1 and len(e.store.runs(tid)) == 1
    world.said = (2, 1)  # there is room again: the work goes on
    world.budget._cached_at = 0
    sup.tick_engines()
    assert len(e.store.active_runs()) == 1


def test_an_old_usage_number_stops_nobody(busy):
    world, e, sup, tid = busy
    world.said, world.real = (95, 1), (3, 0)
    world.budget._cached_at = 0
    sup.tick_engines()
    assert world.probes == 1 and not e.stopped and len(e.store.active_runs()) == 1


def test_unreadable_usage_and_other_tools_are_left_alone(busy):
    world, e, sup, tid = busy
    world.budget.fetch = lambda: None
    world.budget._cached_at = 0
    sup.tick_engines()
    assert not e.stopped
    e.store.update_run(e.store.active_runs()[0]["id"], tool="codex")
    world.budget.fetch, world.said = world.fetch, (95, 1)
    world.budget._cached_at = 0
    sup.tick_engines()
    assert not e.stopped
