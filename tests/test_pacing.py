"""Hysteresis of the usage pacing (T-326): koi pauses above the limit and goes on `billing.pace_resume_margin` under it."""

import datetime as dt

import pytest

from koi import config as config_mod
from koi import ops, pause_check, usage
from koi.budget import SubscriptionBudget
from koi.pacing import SESSION_SECONDS, WEEK_SECONDS, Pace, PaceHold
from koi.store import Store

from engine_helpers import make_engine

UTC = dt.timezone.utc


class Clock:
    """A subscription whose usage and time the test moves. Session limit +30, week limit +10.
    Nothing is kept for the person, so the even pace is the time passed; other lines: `test_pacing_line.py`."""

    def __init__(self, cfg, tmp_path, session=(5, 50), week=(5, 50)):
        cfg.billing.max_parallel, cfg.billing.pace, cfg.billing.reserve_for_me = 3, "even", 0
        self.cfg, self.db = cfg, tmp_path / "global.db"
        self.now = dt.datetime.now(UTC).replace(microsecond=0)
        self.session, self.week = session[0], week[0]
        self.session_end = self.now + dt.timedelta(seconds=SESSION_SECONDS * (1 - session[1] / 100))
        self.week_end = self.now + dt.timedelta(seconds=WEEK_SECONDS * (1 - week[1] / 100))
        self.budget = self.make()

    def make(self):
        return SubscriptionBudget(self.cfg, Store(self.db), max_age_s=0, clock=lambda: self.now, fetch=lambda: usage.Usage(
            session=usage.Window(self.session, self.session_end), weeks=[usage.Window(self.week, self.week_end)],
            subscription=True))

    def pass_points(self, points, length=SESSION_SECONDS):
        self.now += dt.timedelta(seconds=length * points / 100)

    def state(self, i):
        return self.budget.gate().windows[i]["state"]


@pytest.mark.parametrize("kind,i,length,start,limit", [
    ("session_pace", 0, SESSION_SECONDS, {"session": (41, 10)}, 30), ("week_pace", 1, WEEK_SECONDS, {"week": (31, 20)}, 10)])
def test_waits_until_the_margin_under_the_limit(cfg, tmp_path, kind, i, length, start, limit):
    c = Clock(cfg, tmp_path, **start)
    if i:  # the session must not move under the test of the week
        cfg.billing.pace = "week"
    g = c.budget.gate()
    assert g.allowed == 0 and g.kind == kind
    assert g.resume_at == c.now + dt.timedelta(seconds=length * 0.03)  # +(limit + 1) now, goes on at limit - 2
    assert "to catch up, 2 under the limit" in g.message and "billing.pace_resume_margin: 2" in g.message
    assert g.numbers.endswith(f"{limit + 1} ahead (limit +{limit})") and "2 under the limit" in g.reason
    c.pass_points(1.5, length)  # under the limit again, but not by the margin
    assert c.budget.gate().allowed == 0 and c.state(i) == "stop"
    c.now = g.resume_at
    assert c.budget.gate().allowed == 1 and c.state(i) == "slow"
    c.pass_points(-1.5, length)  # going on: now the limit itself counts, not the margin
    assert c.budget.gate().allowed == 1


def test_a_first_look_inside_the_margin_does_not_pause(cfg, tmp_path):
    assert Clock(cfg, tmp_path, session=(39, 10)).budget.gate().allowed == 1


def test_one_more_percent_after_the_wake_up_does_not_pause_again(cfg, tmp_path):
    c = Clock(cfg, tmp_path, session=(41, 10))
    c.now = c.budget.gate().resume_at
    assert c.budget.gate().allowed == 1
    c.session += 1
    assert c.budget.gate().allowed == 1
    c.session += 2
    assert c.budget.gate().allowed == 0


def test_the_hold_survives_a_restart_and_ends_with_the_window(cfg, tmp_path):
    c = Clock(cfg, tmp_path, session=(41, 10))
    c.budget.gate()
    c.pass_points(1.5)
    assert c.make().gate().allowed == 0
    c.now = c.session_end + dt.timedelta(seconds=1)
    c.session_end, c.session = c.now + dt.timedelta(seconds=SESSION_SECONDS), 29
    c.week = 5
    assert c.make().gate().allowed == 1  # another window: +29 was never over its limit


def test_margin_zero_is_the_limit_and_a_large_margin_stops_at_on_pace(cfg, tmp_path):
    c = Clock(cfg, tmp_path, session=(41, 10))
    cfg.billing.pace_resume_margin = 0
    g = c.budget.gate()
    assert g.resume_at == c.now + dt.timedelta(seconds=SESSION_SECONDS * 0.01)
    c.now = g.resume_at
    assert c.budget.gate().allowed == 1
    assert Pace(used=50, share=.5, line=100, full_max=2, slow_max=4, margin=10).go == 0


def test_bad_stored_hold_is_ignored(tmp_path):
    store = Store(tmp_path / "s.db")
    for bad in ("nope", "[1]", '{"session": 3}'):
        store.set(PaceHold.KEY, bad)
        assert PaceHold(store).held == {}


def test_usage_rows_of_the_cli_show_the_hold(cfg, tmp_path):
    from koi import paths
    from koi.views import usage as usage_view

    c = Clock(cfg, tmp_path, session=(41, 10))
    paths.global_db().parent.mkdir(parents=True, exist_ok=True)
    c.db = paths.global_db()
    c.budget = c.make()
    c.budget.gate()
    c.pass_points(1.5)
    assert usage_view.windows(c.budget.usage(), cfg, c.now)[0]["state"] == "stop"


@pytest.fixture
def paused(cfg, tmp_path):
    c = Clock(cfg, tmp_path, session=(41, 10))
    e = make_engine(cfg, lambda role, spec: None)
    e.set_budget(c.budget)
    e.said = []
    e.notify = lambda text, **k: e.said.append(text)
    return c, e, type("Sup", (), {"sub_budget": c.budget, "engines": {"p": e}})()


def _expire(e):
    e.store.set("paused_until", (dt.datetime.now(UTC) - dt.timedelta(seconds=1)).isoformat())


def test_an_early_wake_up_waits_on_without_a_word(paused):
    c, e, sup = paused
    e._pause_for("pacing", c.budget.gate().resume_at, c.budget.gate())
    e.said.clear()
    c.pass_points(1.5)
    c.session += 1  # more was used than the pause knew
    _expire(e)
    pause_check.recheck(sup)
    assert e.usage_paused() and e.said == []
    assert e.paused_until() == c.budget.gate().resume_at > c.now
    assert "42% used" in e.store.get("pause_info")
    c.now = e.paused_until()
    _expire(e)
    assert not e.usage_paused() and e.said == ["Resuming after the pause."]
    assert c.budget.gate().allowed == 1


def test_a_pause_does_not_end_inside_the_margin_unless_forced(paused):
    c, e, sup = paused
    e._pause_for("pacing", c.budget.gate().resume_at, c.budget.gate())
    c.pass_points(1.5)
    pause_check.recheck(sup)
    assert e.usage_paused()
    ops.resume(e.store, e.board, force=True)
    pause_check.recheck(sup)
    assert not e.usage_paused() and c.budget.gate().allowed == 1


def test_config(tmp_path):
    f = tmp_path / "p.yaml"
    head = "project:\n  name: x\n  repo: /tmp\n"
    f.write_text(head)
    assert config_mod.load(f, with_secrets=False).billing.pace_resume_margin == 2
    f.write_text(head + "billing:\n  pace_resume_margin: 5\n")
    assert config_mod.load(f, with_secrets=False).billing.pace_resume_margin == 5
    for bad in ("-1", "true", "many", "101"):
        f.write_text(head + f"billing:\n  pace_resume_margin: {bad}\n")
        with pytest.raises(ValueError):
            config_mod.load(f, with_secrets=False)
