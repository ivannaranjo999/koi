"""A usage reset while koi waits (2026-12-23): `/usage` went on saying 37%, and koi would have waited until the next day."""

import datetime as dt
import json

import pytest

from koi import live_usage, ops, pause_check, speed, usage, usage_probe
from koi.budget import SubscriptionBudget
from koi.store import Store

from engine_helpers import make_engine

UTC = dt.timezone.utc
T0 = dt.datetime.now(UTC).replace(microsecond=0)
SESSION_END, WEEK_END = T0 + dt.timedelta(hours=2, minutes=30), T0 + dt.timedelta(days=6)


class World:
    def __init__(self, cfg, tmp_path, session=77.0, week=37.0):
        cfg.billing.pace, cfg.billing.reserve_for_me = "even", 0.1
        self.now, self.cfg, self.db = T0, cfg, tmp_path / "global.db"
        self.said, self.real, self.probes = (session, week), None, 0
        self.budget = self.make()

    def make(self):
        return SubscriptionBudget(self.cfg, Store(self.db), fetch=self.fetch, max_age_s=0, clock=self.clock, probe=self.probe)

    def clock(self):
        self.now += dt.timedelta(seconds=1)
        return self.now

    def fetch(self):
        return usage.Usage(session=usage.Window(self.said[0], SESSION_END), weeks=[usage.Window(self.said[1], WEEK_END)],
                           subscription=True)

    def signal(self, session, week, end=SESSION_END):
        return live_usage.LimitSignal({"session": usage.Window(session, end), "week": usage.Window(week, WEEK_END)})

    def probe(self):
        self.probes += 1
        return self.signal(*self.real, SESSION_END + dt.timedelta(hours=2)) if self.real else None

    def pct(self, b=None):
        u = (b or self.budget).usage(fresh=True)
        return u.session.pct, u.weeks[0].pct


@pytest.fixture
def world(cfg, tmp_path):
    return World(cfg, tmp_path)


def test_a_real_request_after_a_reset_beats_a_stale_usage(world):
    assert world.pct() == (77, 37)
    world.real = (3, 0)
    world.budget.check_now()
    assert world.pct() == (3, 0) and world.budget.gate().allowed > 0
    assert world.pct(world.make()) == (3, 0)  # kept over a restart of koi
    world.said = (3, 5)  # `/usage` moves again: it is newer now
    assert world.pct() == (3, 5)


def test_a_first_check_without_any_reading_trusts_the_request(world):
    world.real = (3, 0)
    world.budget.check_now()
    assert world.pct() == (3, 0)


def test_a_quiet_agents_old_output_does_not_undo_a_reset(world, tmp_path):
    def write(path, week):
        path.write_text(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
            "seven_day": {"utilization": week, "resetsAt": WEEK_END.timestamp()}}}}) + "\n")
        return path

    old, new = write(tmp_path / "old.jsonl", 0.37), tmp_path / "new.jsonl"
    paths = [old]
    world.budget.watch("p", lambda: paths)
    assert world.pct()[1] == 37
    paths.append(write(new, 0.01))
    assert world.pct()[1] == 1 and world.pct()[1] == 1


def test_checks_are_rare_unless_asked(world):
    for _ in range(3):
        world.budget.check_now(900)
    assert world.probes == 1
    world.budget.check_now()
    assert world.probes == 2


@pytest.fixture
def paused(world, cfg):
    e = make_engine(cfg, lambda role, spec: None)
    e.set_budget(world.budget)
    sup = type("Sup", (), {"sub_budget": world.budget, "engines": {"p": e}})()
    e._pause_for("week pacing", T0 + dt.timedelta(hours=20), world.budget.gate())
    return sup, e


def test_the_pause_ends_after_a_reset(world, paused):
    sup, e = paused
    pause_check.recheck(sup)
    assert e.usage_paused()
    world.real = (3, 0)
    pause_check.recheck(sup)
    assert e.usage_paused() and world.probes == 1  # asked a moment ago
    ops.resume(e.store, e.board, force=True)
    pause_check.recheck(sup)
    assert world.probes == 2 and not e.usage_paused() and world.budget.gate().allowed > 0
    assert not e.store.get(pause_check.ASK)


def test_usage_itself_can_end_the_pause(world, paused):
    sup, e = paused
    world.said = (2, 1)
    pause_check.recheck(sup)
    assert not e.usage_paused()


def test_unreadable_usage_never_ends_a_pause(world, paused):
    sup, e = paused
    world.budget.fetch = lambda: None
    pause_check.recheck(sup)
    assert e.usage_paused()


def test_a_refused_run_keeps_koi_waiting_until_usage_really_falls(cfg, tmp_path):
    world = World(cfg, tmp_path, session=50, week=10)  # `/usage` sees nothing wrong
    e = make_engine(cfg, lambda role, spec: None)
    e.set_budget(world.budget)
    sup = type("Sup", (), {"sub_budget": world.budget, "engines": {"p": e}})()
    e._pause_for("usage limit hit", T0 + dt.timedelta(hours=2), world.budget.gate(), hit=True)
    pause_check.recheck(sup)
    assert e.usage_paused()
    world.said = (0, 10)
    pause_check.recheck(sup)
    assert not e.usage_paused()


def test_probe_reads_the_numbers_of_a_real_request(tmp_path, monkeypatch):
    claude = tmp_path / "claude"
    line = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
        "five_hour": {"utilization": 0.03, "resetsAt": SESSION_END.timestamp()}}}})
    claude.write_text(f"#!/bin/sh\n[ -z \"$CLAUDE_CODE_OAUTH_TOKEN\" ] && echo '{line}'\n")
    claude.chmod(0o755)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "x")
    assert usage_probe.probe(str(claude)).windows["session"].pct == 3
    assert usage_probe.probe(str(tmp_path / "missing")) is None


def test_the_speed_panel_has_the_windows_while_every_slot_is_busy(world, cfg):
    e = make_engine(cfg, lambda role, spec: None)
    e.set_budget(world.budget)
    sup = e._solo_supervisor()
    assert sup.speed_facts()["windows"] == []  # nothing read yet, and it does not read by itself
    world.pct()
    facts = sup.speed_facts()  # no gate was asked: nothing could start
    assert sup.last_gate_info is None
    info = speed.speed_info(None, running=2, mx=2, windows=facts["windows"])
    assert info["cause"] == "full" and [(w["name"], w["pct"]) for w in info["windows"]] == [("session", 77), ("week", 37)]
