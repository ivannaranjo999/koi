"""T-588: the even pace ends at koi's own stop line (`billing.reserve_for_me`), not at 100%, and the allowance shrinks
towards the reset, so a koi that always works at the edge neither waits for the reset nor leaves usage behind."""

import datetime as dt

import pytest

from koi import digest, fixed_values, pacing, usage
from koi.budget import SubscriptionBudget
from koi.config import BillingConfig
from koi.pacing import SESSION_SECONDS, WEEK_SECONDS, Pace, pace_of
from koi.store import Store

UTC = dt.timezone.utc
START = dt.datetime(2026, 12, 22, 19, tzinfo=UTC)
LENGTH = {"session": SESSION_SECONDS, "week": WEEK_SECONDS}
LINES = (100, 95, 90, 70, 60)


class Window:
    """One window of a real budget; the other one is idle. Usage is reported in whole percent, as `/usage` does."""

    def __init__(self, cfg, tmp_path, name, line, pace="even"):
        b = cfg.billing
        b.max_parallel, b.pace, b.reserve_for_me = 3, pace, 1 - line / 100
        self.cfg, self.name, self.line, self.length = cfg, name, line, LENGTH[name]
        self.used, self.now, self.end = 0.0, START, START + dt.timedelta(seconds=self.length)
        self.db = tmp_path / "global.db"
        self.budget = self.make()

    def make(self):
        return SubscriptionBudget(self.cfg, Store(self.db), max_age_s=-1, clock=lambda: self.now, fetch=self.read)

    def read(self):
        w, idle = usage.Window(int(self.used + 1e-9), self.end), usage.Window(0, None)
        return usage.Usage(session=w if self.name == "session" else idle, weeks=[w] if self.name == "week" else [idle],
                           subscription=True)

    def at(self, share, used=None):
        self.now = START + dt.timedelta(seconds=self.length * share)
        self.used = self.used if used is None else used
        return self.budget.gate(fresh=True)

    def row(self):
        return next(w for w in self.budget.windows_info(self.budget.usage(fresh=True)) if w["name"] == self.name)


def simulate(w, steps=500, per_agent=0.4):
    """Always more work than koi allows: every allowed agent uses `per_agent` points per step (0.2% of the window).
    (share of the window when the line was reached or None, number of pauses, used % at the reset)."""
    reached, pauses, waiting = None, 0, False
    for i in range(steps):
        g = w.at(i / steps)
        if g.kind == "stop_line" and reached is None:
            reached = i / steps
        pauses += g.allowed == 0 and not waiting
        waiting = g.allowed == 0
        w.used += g.allowed * per_agent
    return reached, pauses, w.used


@pytest.mark.parametrize("name,pace", [("session", "even"), ("session", "session"), ("week", "even"), ("week", "week")])
@pytest.mark.parametrize("line", LINES)
def test_working_at_the_edge_uses_the_window_up_to_the_line_and_not_early(cfg, tmp_path, name, line, pace):
    reached, pauses, used = simulate(Window(cfg, tmp_path, name, line, pace))
    assert reached is None or reached >= 0.95, f"the line was reached after {reached:.0%} of the window"
    assert line * 0.95 <= used <= line + 1.5  # the last step may cross the line by what one step uses
    assert pauses <= line / 2  # each pause waits for at least about the resume margin of 2 points


def test_the_week_that_waited_a_day_for_its_reset(cfg, tmp_path):
    """At the line 90 a week that runs 10 points ahead of the time passed is used up 34 hours before its reset."""
    w = Window(cfg, tmp_path, "week", 90)
    assert w.at(0.8, 82).allowed == 0  # +2 against the time passed, but 10 ahead of the pace that ends at 90
    assert w.row()["target"] == 72 and w.row()["ahead"] == 10 and w.row()["slow"] == 9


def test_with_nothing_kept_the_target_is_the_time_passed():
    for share in (0, 0.2, 0.5, 0.8):
        p = pace_of("week", usage.Window(50, START + dt.timedelta(seconds=WEEK_SECONDS * (1 - share))),
                    BillingConfig(reserve_for_me=0), START)
        assert p.target == pytest.approx(share * 100) and p.slow == pytest.approx(10) and p.full == pytest.approx(5)
    late = Pace(95, 0.9, 100, 5, 10, 2)
    assert late.slow == pytest.approx(5) and late.full == pytest.approx(2.5) and late.go == pytest.approx(3)


@pytest.mark.parametrize("name", ["session", "week"])
@pytest.mark.parametrize("line", LINES)
def test_a_new_window_starts_at_full_speed(cfg, tmp_path, name, line):
    w = Window(cfg, tmp_path, name, line)
    assert w.at(0.001, 0).allowed == 3 and w.at(0.01, 5).allowed == 3
    assert w.row()["slow"] == min({"session": 30, "week": 10}[name], round((line - line * 0.01) / 2))


@pytest.mark.parametrize("name", ["session", "week"])
@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("margin", [0, 2, 50])
def test_the_resume_time_is_the_moment_koi_goes_on(cfg, tmp_path, monkeypatch, name, line, margin):
    monkeypatch.setattr(fixed_values, "PACE_RESUME_MARGIN", margin)
    for share in (0, 0.1, 0.4, 0.7, 0.9, 0.97):
        w = Window(cfg, tmp_path, name, line)
        w.budget.pace_hold.clear()
        w.at(share)
        used = int(share * line + pace_of(name, w.read().session if name == "session" else w.read().weeks[0],
                                          cfg.billing, w.now).slow) + 1
        if used >= line:
            continue
        g = w.at(share, used)
        assert g.allowed == 0 and w.now < g.resume_at <= w.end and w.row()["state"] == "stop"
        minute = dt.timedelta(minutes=1)
        if g.resume_at - w.now > 2 * minute:  # a shorter pause is rounded up to a minute
            w.now = g.resume_at - minute
            early = w.budget.gate(fresh=True)
            assert early.allowed == 0 and abs(early.resume_at - g.resume_at) < dt.timedelta(milliseconds=1) + (
                minute if early.resume_at - w.now <= minute else dt.timedelta())
        w.now = g.resume_at
        assert w.now == w.end or w.budget.gate(fresh=True).allowed >= 1, (share, used)


def test_a_restart_during_a_pause_keeps_the_pause_and_its_end(cfg, tmp_path):
    w = Window(cfg, tmp_path, "week", 70)
    until = w.at(0.8, 64).resume_at  # target 56, allowance 7
    assert w.at(0.83).allowed == 0  # 5.9 ahead, under the allowance 5.95 but not by the margin
    w.budget = w.make()
    g = w.budget.gate()
    assert g.allowed == 0 and abs(g.resume_at - until) < dt.timedelta(milliseconds=1)
    w.now = until
    assert w.make().gate().allowed >= 1


def test_a_changed_line_counts_at_once(cfg, tmp_path):
    w = Window(cfg, tmp_path, "week", 90)
    assert w.at(0.5, 48).allowed == 3  # target 45
    cfg.billing.reserve_for_me = 0.4
    g = w.budget.gate()
    assert g.allowed == 0 and "even pace 30%" in g.numbers and w.row()["target"] == 30
    cfg.billing.reserve_for_me = 0.1  # back during the pause: 3 ahead is under 10 - 2, so koi goes on
    assert w.budget.gate().allowed == 3 and w.row()["state"] == "ok"
    cfg.billing.reserve_for_me = 0.55
    assert w.budget.gate().kind == "stop_line"


def test_nothing_left_for_koi_and_no_allowance_do_not_fail(cfg, tmp_path, monkeypatch):
    w = Window(cfg, tmp_path, "week", 0)
    g = w.at(0.5, 0)
    assert g.allowed == 0 and g.resume_at == w.end and w.row()["target"] == 0
    cfg.billing.reserve_for_me = 0.3
    monkeypatch.setattr(fixed_values, "PACE_WEEK_FULL", 0)
    monkeypatch.setattr(fixed_values, "PACE_WEEK_SLOW", 0)
    assert w.at(0.5, 35).allowed == 3
    g = w.at(0.5, 36)
    assert g.allowed == 0
    w.now = g.resume_at
    assert w.budget.gate().allowed == 3


def test_the_forecast_warns_exactly_when_the_window_is_ahead(cfg):
    now, end = START, START + dt.timedelta(seconds=WEEK_SECONDS / 2)
    cfg.billing.reserve_for_me = 0.1
    for used in (30, 44, 46, 70):
        w = usage.Window(used, end)
        projected = pacing.forecast("week", w, now)
        assert projected == pytest.approx(used * 2)
        d = digest.Digest(project="p", since=now.isoformat(), now=now.isoformat(), usage_known=True, week_pct=used,
                          week_projected=projected, week_line=pacing.stop_line(cfg.billing))
        assert ("90% line hits first" in digest.render(d)) == (pace_of("week", w, cfg.billing, now).ahead > 0)
