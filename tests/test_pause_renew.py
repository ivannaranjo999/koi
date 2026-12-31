"""T-659: while koi waits, the pause sentence and the resume time follow the newest usage reading, quietly."""

import datetime as dt
import json

import pytest

from koi import budget as budget_mod
from koi import pause, pause_check, usage
from koi.budget import SubscriptionBudget
from koi.store import Store

from engine_helpers import make_engine

UTC = dt.timezone.utc
T0 = dt.datetime.now(UTC).replace(microsecond=0)
WEEK_END = T0 + dt.timedelta(seconds=0.74 * 7 * 86400)  # 26% of the week passed: even pace 23% of a 90% line


class Claude:
    """A usage budget whose reading the test sets, shared by the engines it is given to."""

    def __init__(self, cfg, tmp_path, week=34.0, engines=1):
        cfg.billing.pace, cfg.billing.reserve_for_me = "even", 0.1
        self.week = week
        self.budget = SubscriptionBudget(cfg, Store(tmp_path / "global.db"), fetch=self.fetch, max_age_s=0,
                                         clock=lambda: T0)
        self.engines = []
        for _ in range(engines):
            e = make_engine(cfg, lambda role, spec: None)
            e.set_budget(self.budget)
            self.engines.append(e)
        self.e = self.engines[0]
        self.sup = type("Sup", (), {"sub_budget": self.budget,
                                    "engines": {str(i): e for i, e in enumerate(self.engines)}})()
        self.said = []

    def fetch(self):
        return usage.Usage(weeks=[usage.Window(self.week, WEEK_END)], subscription=True)

    def pause(self, hit=False, resume=None):
        gate = self.budget.gate()
        for e in self.engines:
            e._set_pause(resume or gate.resume_at, gate, hit=hit)
            e.notify = lambda text, *a, **k: self.said.append((k.get("kind"), text))
            e.send_digest = lambda: self.said.append(("digest", ""))

    def reading(self, week):
        self.week = week
        pause_check.recheck(self.sup)

    def state(self, i=0):
        return pause.pause_state(self.engines[i].store)

    def sentence(self):
        return pause.pause_detail(self.state(), raw=True)

    def row(self):
        return self.budget.windows_info(self.budget.usage())[0]

    def info(self):
        return json.loads(self.e.store.get("pause_info"))


@pytest.fixture
def claude(cfg, tmp_path):
    return Claude(cfg, tmp_path)


def agrees(c):
    w = c.row()
    assert f"week {w['pct']}% used, even pace {w['target']}%" in c.sentence()
    assert f"{w['ahead']} ahead (limit +{w['slow']})" in c.sentence()


def test_a_lower_reading_that_still_waits_moves_sentence_and_time_quietly(claude):
    claude.pause()
    before = claude.e.paused_until()
    agrees(claude)
    decisions, events = claude.e.store.decisions(), claude.e.store.events()
    claude.reading(33.0)
    assert claude.e.usage_paused() and "week 33% used" in claude.sentence()
    agrees(claude)
    assert claude.e.paused_until() == claude.budget.gate().resume_at < before
    assert claude.state()["until"] == claude.e.paused_until().isoformat()
    assert claude.said == [] and claude.e.store.decisions() == decisions and claude.e.store.events() == events


def test_a_higher_reading_moves_the_resume_time_later(claude):
    claude.pause()
    before = claude.e.paused_until()
    claude.reading(40.0)
    assert claude.e.paused_until() > before and "week 40% used" in claude.sentence()
    agrees(claude)
    assert claude.said == []


def test_a_reading_with_room_resumes_with_one_message(claude):
    claude.pause()
    claude.reading(10.0)
    assert not claude.e.usage_paused() and [k for k, _ in claude.said] == ["resume"]


def test_all_projects_on_the_account_show_the_same_pause(cfg, tmp_path):
    claude = Claude(cfg, tmp_path, engines=2)
    claude.pause()
    claude.reading(33.0)
    assert claude.state(0) == claude.state(1) and "week 33% used" in claude.state(1)["numbers"]


def test_a_refused_run_keeps_hit_used_and_its_later_end(claude):
    claude.pause(hit=True, resume=T0 + dt.timedelta(days=4))
    used = claude.info()["used"]
    claude.reading(33.0)  # `/usage` lags: the end does not move earlier
    info = claude.info()
    assert info["hit"] is True and info["used"] == used == {"week": 34}
    assert claude.e.paused_until() == T0 + dt.timedelta(days=4) and "week 33% used" in claude.sentence()
    claude.reading(88.0)  # a later end is taken
    assert claude.e.paused_until() == claude.budget.gate().resume_at > T0 + dt.timedelta(days=4)
    claude.reading(20.0)  # fell far enough: ends early, as before
    assert not claude.e.usage_paused()


def test_a_refused_run_does_not_end_early_on_a_small_fall(claude):
    claude.pause(hit=True)
    claude.reading(29.0)  # room by the gate, but less than 10 points below the refusal
    assert claude.e.usage_paused() and claude.info()["used"] == {"week": 34}


def test_unreadable_usage_leaves_the_pause_as_it_was(claude):
    claude.pause()
    before = claude.info()
    claude.budget.fetch = lambda: None
    pause_check.recheck(claude.sup)
    assert claude.info() == before


def test_a_pause_by_the_person_stays_theirs(claude):
    claude.pause()
    claude.e.store.set("paused", "1")
    claude.reading(33.0)
    assert claude.state()["by"] == "you" and claude.e.store.get("paused") == "1"


def test_the_stored_tool_stays(claude):
    claude.pause()
    info = claude.info()
    claude.e.store.set("pause_info", json.dumps({**info, "tool": "claude"}))
    claude.reading(33.0)
    assert claude.info()["tool"] == "claude"


def test_a_gate_without_an_end_keeps_the_stored_one():
    until = T0 + dt.timedelta(hours=1)
    end, info = pause.renewed({}, until, budget_mod.Gate(0, "full", None, "stop_line"), T0)
    assert end == until and info["cause"] == "usage_line"


def test_sentence_and_table_round_alike(cfg, tmp_path):
    claude = Claude(cfg, tmp_path, week=33.5)
    claude.pause()
    agrees(claude)


def test_the_table_and_the_sentence_of_a_tick_are_one_reading(cfg, tmp_path, monkeypatch):
    claude, mono = Claude(cfg, tmp_path), [1000.0]
    monkeypatch.setattr("koi.budget.time.monotonic", lambda: mono[0])
    claude.pause()
    claude.budget.max_age_s = 60
    claude.budget.usage(fresh=True)
    sup = claude.e._solo_supervisor()
    sup.refresh_projects = lambda: None  # no config file on disk in this test
    schedule = sup.tick_engines

    def slow_schedule():
        schedule()
        mono[0] += 100  # the reading grows old while koi schedules

    sup.tick_engines, claude.week = slow_schedule, 33.0
    sup.tick()
    shown = claude.budget.windows_info(claude.budget._cache)[0]["pct"]  # what state.json's table is built from
    assert f"week {shown}% used" in claude.state()["numbers"]
