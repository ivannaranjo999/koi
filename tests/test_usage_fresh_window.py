"""A session window that has not started yet: `/usage` says `0% used` and no time (seen 2026-12-16, T-301)."""

import datetime as dt

import pytest

from koi import doctor, usage
from koi.budget import SubscriptionBudget
from koi.store import Store

NOW = dt.datetime(2026, 12, 16, 19, 0, tzinfo=dt.timezone.utc)
HEAD = "You are currently using your subscription to power your Claude Code usage\n\n"


def _budget(cfg, tmp_path, text, **kw):
    cfg.billing.max_parallel, cfg.billing.pace, cfg.billing.reserve_for_me = 2, "even", 0.1
    return SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: usage.parse(HEAD + text, NOW),
                              clock=lambda: NOW, **kw)


def test_a_window_not_started_has_no_session_limit(cfg, tmp_path):
    b = _budget(cfg, tmp_path, "Current session: 0% used")
    g = b.gate()
    assert (g.allowed, g.kind, g.windows[0]["state"]) == (2, "full", "ok")
    assert "session 0% (window not started yet)" in g.message and "unknown" not in g.message
    assert b.unknown_reset_windows(b.usage()) == []


def test_real_use_without_timing_keeps_the_slow_lane(cfg, tmp_path):
    g = _budget(cfg, tmp_path, "Current session: 30% used").gate()
    assert (g.allowed, g.kind, g.windows[0]["state"]) == (1, "session_pace", "slow")
    assert "reset time is unknown" in g.message


@pytest.mark.parametrize("week,allowed,kind", [
    ("22% used · resets Dec 22, 7pm (UTC)", 1, "week_pace"),   # 14% of the week passed: 8 ahead
    ("40% used · resets Dec 22, 7pm (UTC)", 0, "week_pace"),
    ("91% used · resets Dec 17, 7pm (UTC)", 0, "stop_line"),
])
def test_the_week_still_limits_a_new_session(cfg, tmp_path, week, allowed, kind):
    g = _budget(cfg, tmp_path, f"Current session: 0% used\nCurrent week (all models): {week}").gate()
    assert (g.allowed, g.kind, g.window) == (allowed, kind, "week")


def test_doctor_does_not_warn_about_a_window_not_started(cfg, monkeypatch):
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: HEAD + "Current session: 0% used")
    [c] = doctor.check_usage(cfg)
    assert c.ok and "window not started yet" in c.detail


def test_usage_is_read_again_once_soon_after_a_reset(cfg, tmp_path, monkeypatch):
    b = _budget(cfg, tmp_path, "")
    end, mono, reads = NOW + dt.timedelta(seconds=20), [1000.0], []
    b.clock = lambda: NOW + dt.timedelta(seconds=mono[0] - 1000)
    b.fetch = lambda: reads.append(mono[0] - 1000) or usage.Usage(session=usage.Window(95, end), subscription=True)
    monkeypatch.setattr("koi.budget.time.monotonic", lambda: mono[0])
    for second in range(0, 90, 5):  # the old window stays in `/usage`: the reading is not repeated at every look
        mono[0] = 1000.0 + second
        b.gate()
    assert reads == [0, 30]
