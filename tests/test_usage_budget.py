import datetime as dt
from zoneinfo import ZoneInfo

from koi import usage
from koi.budget import ApiBudget, SubscriptionBudget
from koi.store import Store

MADRID = ZoneInfo("Europe/Madrid")
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=MADRID)

SAMPLE = """You are currently using your subscription to power your Claude Code usage

Current session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)
Current week (all models): 75% used · resets Dec 8, 7pm (Europe/Madrid)

What's contributing to your usage?
Last 24h · 1129 requests · 2 sessions
  99%  Review sessions active over many hours
"""


def test_parse_real_sample():
    u = usage.parse(SAMPLE, NOW)
    assert u.subscription
    assert u.session.pct == 63
    assert u.session.resets == dt.datetime(2026, 12, 8, 15, 10, tzinfo=MADRID)
    assert u.weeks[0].pct == 75
    assert u.weeks[0].resets == dt.datetime(2026, 12, 8, 19, 0, tzinfo=MADRID)
    assert u.peak == 75


def test_parse_reset_variants():
    assert usage.parse_reset("3:10pm (Europe/Madrid)", NOW) == dt.datetime(2026, 12, 8, 15, 10, tzinfo=MADRID)
    assert usage.parse_reset("9am (Europe/Madrid)", NOW) == dt.datetime(2026, 12, 9, 9, 0, tzinfo=MADRID)
    assert usage.parse_reset("Jan 2, 12am (Europe/Madrid)", NOW.replace(month=12, day=30)).year == 2027
    assert usage.parse_reset("someday", NOW) is None
    assert usage.parse_reset("3pm (Not/AZone)", NOW) is None


def test_parse_unknown_text_is_none():
    assert usage.parse("API usage billing\nnothing here", NOW) is None


def _sub(cfg, tmp_path, session, week):
    text = (f"using your subscription\nCurrent session: {session}% used · resets 3:10pm (Europe/Madrid)\n"
            f"Current week (all models): {week}% used · resets Dec 9, 7pm (Europe/Madrid)\n")
    cfg.billing.pace = "burst"  # these tests cover the bands; pacing has its own tests (_paced)
    return SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: usage.parse(text, NOW),
                              clock=lambda: NOW)


def test_subscription_gate_bands(cfg, tmp_path):
    cfg.billing.max_parallel = 3
    assert _sub(cfg, tmp_path, 10, 20).gate().allowed == 3
    assert _sub(cfg, tmp_path, 55, 20).gate().allowed == 1  # slow band: 50%..70%
    gate = _sub(cfg, tmp_path, 40, 71).gate()  # weekly over the 70% line
    assert gate.allowed == 0
    assert gate.resume_at == dt.datetime(2026, 12, 9, 19, 0, tzinfo=MADRID)


def test_subscription_unknown_usage_is_cautious(cfg, tmp_path):
    b = SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: None)
    assert b.gate().allowed == 1


def test_api_caps(cfg, tmp_path):
    cfg.billing.mode = "api"
    cfg.billing.per_day_usd = 1.0
    cfg.billing.per_ticket_usd = 0.5
    store = Store(tmp_path / "db.sqlite")
    b = ApiBudget(cfg, store)
    assert b.gate().allowed == cfg.billing.max_parallel
    rid = store.add_run("T-001", "programmer", "sonnet")
    store.update_run(rid, cost_usd=0.6)
    assert b.ticket_over_budget("T-001")
    assert b.run_budget_usd("T-002") == 0.5
    rid = store.add_run("T-002", "programmer", "sonnet")
    store.update_run(rid, cost_usd=0.5)
    gate = b.gate()
    assert gate.allowed == 0 and "daily cap" in gate.reason


def test_usage_env_drops_credentials():
    env = usage.usage_env({"PATH": "/bin", "CLAUDE_CODE_OAUTH_TOKEN": "x", "ANTHROPIC_API_KEY": "y", "HOME": "/h"})
    assert env == {"PATH": "/bin", "HOME": "/h"}


def test_token_mode_output_is_not_mistaken_for_usage():
    text = "Estimated cost:        $0.0000\nUsage:                 0 input, 0 output, 0 cache read, 0 cache write\n"
    assert usage.parse(text, NOW) is None


# --- billing.pace ---------------------------------------------------------------------------------
import pytest

from koi.budget import SESSION_SECONDS

_END = dt.datetime(2026, 12, 8, 15, 0, tzinfo=MADRID)  # session reset time used below


def _paced(cfg, tmp_path, pct, elapsed_pct, pace="even", resets=_END, week=10):
    now = _END - dt.timedelta(seconds=SESSION_SECONDS * (1 - elapsed_pct / 100))
    u = usage.Usage(session=usage.Window(pct, resets), weeks=[usage.Window(week, None)], subscription=True)
    cfg.billing.max_parallel = 3
    cfg.billing.pace = pace
    return SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: u, clock=lambda: now)


@pytest.mark.parametrize("pct,elapsed,pace,allowed", [
    (5, 10, "even", 3),     # behind pace
    (20, 10, "even", 3),    # exactly at elapsed + margin
    (25, 10, "even", 1),    # slightly ahead
    (40, 10, "even", 1),    # edge of the slow band
    (41, 10, "even", 0),    # far ahead: wait
    (35, 0, "even", 0),
    (45, 10, "even", 0),
    (45, 10, "burst", 3),   # burst = old behaviour
    (35, 0, "burst", 3),
])
def test_pace_table(cfg, tmp_path, pct, elapsed, pace, allowed):
    assert _paced(cfg, tmp_path, pct, elapsed, pace).gate().allowed == allowed


def test_pace_wait_has_reason_and_capped_resume(cfg, tmp_path):
    g = _paced(cfg, tmp_path, 41, 10).gate()
    assert g.allowed == 0 and "pacing" in g.reason
    # resumes when elapsed reaches 13% (41 - 30 + the margin of 2), i.e. 3% of 5 h from now
    now = _END - dt.timedelta(seconds=SESSION_SECONDS * 0.9)
    assert g.resume_at == _END - dt.timedelta(seconds=SESSION_SECONDS * 0.87)
    assert now < g.resume_at <= _END


def test_pace_unknown_reset_takes_slow_lane(cfg, tmp_path):
    g = _paced(cfg, tmp_path, 35, 0, resets=None).gate()
    assert g.allowed == 1 and "reset time unknown" in g.reason
    assert _paced(cfg, tmp_path, 11, 0, resets=None).gate().allowed == 1
    assert _paced(cfg, tmp_path, 10, 0, resets=None).gate().allowed == 3  # up to the margin it cannot be ahead
    assert _paced(cfg, tmp_path, 35, 0, "burst", resets=None).gate().allowed == 3
    assert _paced(cfg, tmp_path, 75, 0, resets=None).gate().allowed == 0  # reserve line still stops


def test_unknown_reset_and_inconsistent_windows(cfg, tmp_path):
    b = _paced(cfg, tmp_path, 30, 50, resets=None, week=20)
    assert b.unknown_reset_windows(b.usage()) == ["session", "weekly"]
    b = _paced(cfg, tmp_path, 0, 50, resets=None)
    assert b.unknown_reset_windows(b.usage()) == []  # not started: nothing to warn about
    b = _paced(cfg, tmp_path, 5, 50, week=20)
    assert b.unknown_reset_windows(b.usage()) == ["weekly"]
    assert b.inconsistent_windows(b.usage()) == []
    b.usage().session.span_s = 3600  # 2.5 h left of a 1 h span
    assert b.inconsistent_windows(b.usage()) == ["session"]


def test_pace_odd_timing_never_blocks(cfg, tmp_path):
    b = _paced(cfg, tmp_path, 35, 0)
    b.clock = lambda: _END + dt.timedelta(hours=1)  # reset already passed
    assert b.gate().allowed == 3
    b.clock = lambda: _END - dt.timedelta(hours=9)  # implausible: more than a window away
    assert b.gate().allowed == 3


def test_pace_stop_line_still_applies(cfg, tmp_path):
    g = _paced(cfg, tmp_path, 75, 90).gate()  # on pace but over the reserve line
    assert g.allowed == 0 and "line" in g.reason


def test_pace_default_and_old_config(tmp_path):
    from koi import config as config_mod
    assert config_mod.BillingConfig().pace == "even"
    f = tmp_path / "p.yaml"
    f.write_text("project:\n  name: x\n  repo: /tmp\nbilling:\n  mode: subscription\n")
    assert config_mod.load(f, with_secrets=False).billing.pace == "even"
    f.write_text("project:\n  name: x\n  repo: /tmp\nbilling:\n  pace: fast\n")
    with pytest.raises(ValueError):
        config_mod.load(f, with_secrets=False)


def test_read_failures_count_real_reads_and_reset_on_success(cfg, tmp_path):
    results = [None, None, None, "ok"]
    text = "using your subscription\nCurrent session: 10% used · resets 3:10pm (Europe/Madrid)\n"
    b = SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), max_age_s=0,
                           fetch=lambda: usage.parse(text, NOW) if results.pop(0) == "ok" else None)
    assert b.read_failures == 0
    for expected in (1, 2, 3):
        assert b.gate().reason.startswith("usage unknown")
        assert b.read_failures == expected
    assert b.gate().reason.startswith("usage session")  # readable again: normal gate
    assert b.read_failures == 0


def test_cached_unknown_usage_is_not_a_new_failure(cfg, tmp_path):
    calls = []
    b = SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), max_age_s=600, fetch=lambda: calls.append(1))
    b.usage(fresh=True)
    for _ in range(5):
        b.gate()
    assert calls == [1] and b.read_failures == 1


FIX = __import__("pathlib").Path(__file__).parent / "fixtures" / "usage"
NOW2 = dt.datetime(2026, 12, 11, 12, 0, tzinfo=MADRID)


def _fx(name):
    return usage.parse((FIX / name).read_text(), NOW2)


def test_fixture_old_format():
    u = _fx("old.txt")
    assert u.session.pct == 63 and u.weeks[0].pct == 75
    assert u.session.resets == dt.datetime(2026, 12, 8, 15, 10, tzinfo=MADRID).replace(year=2027)
    assert u.session.span_s is None and u.weeks[0].day is None


def test_fixture_new_format():
    u = _fx("new.txt")
    assert u.session.pct == 72
    assert u.session.resets == dt.datetime(2026, 12, 11, 18, 40, tzinfo=MADRID)
    assert (u.session.span_part_s, u.session.span_s) == (4 * 3600 + 23 * 60, 5 * 3600)
    assert u.weeks[0].pct == 73
    assert u.weeks[0].resets == dt.datetime(2026, 12, 15, 19, 0, tzinfo=MADRID)
    assert u.weeks[0].day == (3, 7)


def test_fixture_reordered_and_unknown_segments():
    u = _fx("reordered.txt")
    assert u.session.resets == dt.datetime(2026, 12, 11, 18, 40, tzinfo=MADRID)
    assert u.session.span_s == 5 * 3600
    assert u.weeks[0].resets == dt.datetime(2026, 12, 15, 19, 0, tzinfo=MADRID)
    assert u.weeks[0].day == (3, 7)


def test_fixture_garbage():
    assert _fx("garbage.txt") is None


def test_comma_separated_reset_still_works():
    u = usage.parse("Current session: 10% used, resets 3pm (Europe/Madrid)", NOW2)
    assert u.session.resets == dt.datetime(2026, 12, 11, 15, 0, tzinfo=MADRID)


def test_fetch_raw_none_on_failure():
    assert usage.fetch_raw("/nonexistent/claude-bin") is None


def test_summary_shows_reset_time_unknown_per_window():
    u = usage.Usage(session=usage.Window(40, None), weeks=[usage.Window(75, dt.datetime(2026, 12, 8, 19, 0, tzinfo=MADRID))])
    s = u.summary()
    assert s.startswith("session 40% (reset time unknown), week 75% (resets ")
    assert "reset time unknown" not in s.split("week")[1]
    assert usage.any_reset_unknown(u)


def test_summary_unchanged_when_every_window_has_a_reset():
    when = dt.datetime(2026, 12, 8, 15, 10, tzinfo=MADRID)
    u = usage.Usage(session=usage.Window(63, when), weeks=[usage.Window(75, when)])
    assert "unknown" not in u.summary()
    assert not usage.any_reset_unknown(u)


def test_usage_text_says_reset_unknown_for_a_window_without_reset():
    from koi import ops

    text = "Current session: 40% used\nCurrent week (all models): 75% used · resets Dec 8, 7pm (Europe/Madrid)\n"
    lines = ops.usage_text(usage.parse(text, NOW)).splitlines()
    assert lines[0].startswith("session 40% · ") and lines[0].endswith("reset unknown")
    assert len(lines) == 2 and lines[1].startswith("week ")


def test_digest_usage_keeps_session_window_without_reset():
    import json

    from koi import cli, paths

    state = paths.state_json()
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"usage": {"summary": "x", "windows": [
        {"name": "session", "pct": 40.0, "resets": None},
        {"name": "week", "pct": 75.0, "resets": "2026-12-08T15:10:00+00:00"}]}}))
    u = cli._digest_usage()
    assert u.session.pct == 40 and u.session.resets is None
    assert [w.pct for w in u.weeks] == [75]
    assert "session 40% (reset time unknown)" in u.summary()


def test_status_text_gets_usage_from_supervisor_state(cfg):
    import json

    from koi import cli, ops, paths
    from koi.board import Board
    from koi.store import Store

    state = paths.state_json()
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"usage": {"summary": "x", "windows": [
        {"name": "session", "pct": 40.0, "resets": None}]}}))
    text = ops.status_text(cfg, Store(cfg.db_path), Board(cfg.board_dir), False, usage=cli._digest_usage())
    assert "session 40% · slow · reset unknown" in text


# --- weekly pacing (T-209) -------------------------------------------------------------------------
from koi.budget import WEEK_SECONDS

_WEND = dt.datetime(2026, 12, 8, 19, 0, tzinfo=MADRID)  # week reset time used below


def _weekly(cfg, tmp_path, pct, elapsed_pct, pace="even", resets=_WEND, session=5, margin=None):
    now = _WEND - dt.timedelta(seconds=WEEK_SECONDS * (1 - elapsed_pct / 100))
    u = usage.Usage(session=usage.Window(session, now + dt.timedelta(hours=4)),
                    weeks=[usage.Window(pct, resets)], subscription=True)
    cfg.billing.max_parallel = 3
    cfg.billing.pace = pace
    if margin is not None:
        cfg.billing.pace_week_full, cfg.billing.pace_week_slow = margin, margin + 0.05
    return SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: u, clock=lambda: now)


@pytest.mark.parametrize("pct,elapsed,allowed", [
    (5, 2, 3),      # early week, within margin
    (20, 2, 0),     # early week, 18 ahead: wait
    (9, 2, 1),      # early week, 7 ahead: 1 agent
    (40, 2, 0),     # early week, far ahead: wait
    (44, 40, 3),    # on pace
    (47, 40, 1),    # 7 ahead (full 5, slow 10)
    (55, 20, 0),    # over the band
    (65, 80, 3),    # below pace at a fixed-line level
    (69, 85, 3),
])
def test_week_pace_table(cfg, tmp_path, pct, elapsed, allowed):
    assert _weekly(cfg, tmp_path, pct, elapsed).gate().allowed == allowed


def test_week_pace_late_week_stop_line(cfg, tmp_path):
    assert _weekly(cfg, tmp_path, 80, 90).gate().allowed == 0  # 80% > the 70% reserve line
    cfg.billing.reserve_for_me = 0.1
    assert _weekly(cfg, tmp_path, 80, 90).gate().allowed == 3  # below pace
    assert _weekly(cfg, tmp_path, 90, 90).gate().allowed == 0


def test_week_pace_wait_text_and_resume(cfg, tmp_path):
    g = _weekly(cfg, tmp_path, 40, 2).gate()
    assert g.allowed == 0
    assert "week 40% used but 2% of the week has passed" in g.reason and "week to catch up" in g.reason
    now = _WEND - dt.timedelta(seconds=WEEK_SECONDS * 0.98)
    assert g.resume_at == _WEND - dt.timedelta(seconds=WEEK_SECONDS * 0.68)  # goes on at 40 - 10 + 2 = 32% elapsed
    assert now < g.resume_at <= _WEND


def test_week_pace_slow_text(cfg, tmp_path):
    g = _weekly(cfg, tmp_path, 47, 40).gate()
    assert g.allowed == 1 and "week 47% used but 40% of the week has passed, 7 ahead (limit +10): pacing to 1 agent" in g.reason


def test_week_margin_is_configurable(cfg, tmp_path):
    assert _weekly(cfg, tmp_path, 20, 2, margin=0.2).gate().allowed == 3  # full 0.2, slow 0.25


def test_pace_session_ignores_week_and_week_ignores_session(cfg, tmp_path):
    assert _weekly(cfg, tmp_path, 40, 2, pace="session").gate().allowed == 3
    assert _weekly(cfg, tmp_path, 40, 2, pace="burst").gate().allowed == 3
    assert _weekly(cfg, tmp_path, 40, 2, pace="week").gate().allowed == 0
    b = _paced(cfg, tmp_path, 41, 10, pace="week")  # session far ahead, week unpaced
    assert b.gate().allowed == 3


def test_week_unknown_reset_falls_back_to_fixed_line(cfg, tmp_path):
    assert _weekly(cfg, tmp_path, 40, 2, resets=None).gate().allowed == 3
    assert _weekly(cfg, tmp_path, 60, 2, resets=None).gate().allowed == 1  # 50..70% slow band
    assert _weekly(cfg, tmp_path, 60, 2, pace="burst").gate().allowed == 1


def test_on_pace_session_not_slowed_by_fixed_line(cfg, tmp_path):
    assert _paced(cfg, tmp_path, 60, 55).gate().allowed == 3  # on pace at 60%
    assert _paced(cfg, tmp_path, 60, 55, pace="burst").gate().allowed == 1


def test_pace_config_values(tmp_path):
    from koi import config as config_mod
    f = tmp_path / "p.yaml"
    for v in ("session", "week", "even", "burst"):
        f.write_text(f"project:\n  name: x\n  repo: /tmp\nbilling:\n  pace: {v}\n  pace_margin_week: 0.05\n")
        c = config_mod.load(f, with_secrets=False)
        assert c.billing.pace == v and c.billing.pace_week_full == 0.05 and c.billing.pace_week_slow == 0.1
    assert (config_mod.BillingConfig().pace_week_full, config_mod.BillingConfig().pace_week_slow) == (0.05, 0.1)
    f.write_text("project:\n  name: x\n  repo: /tmp\nbilling:\n  pace_margin_week: 2\n")
    with pytest.raises(ValueError):
        config_mod.load(f, with_secrets=False)


def test_gate_kinds_and_messages(cfg, tmp_path):
    cfg.billing.max_parallel = 3
    g = _sub(cfg, tmp_path, 10, 20).gate()
    assert g.kind == "full" and "3 agents" in g.message
    g = _sub(cfg, tmp_path, 55, 20).gate()
    assert g.kind == "slow_band" and "billing.slow_band" in g.message and "1 of 3" in g.message
    assert g.setting == "billing.slow_band"
    g = _sub(cfg, tmp_path, 40, 71).gate()
    assert g.kind == "stop_line" and "billing.reserve_for_me" in g.message and g.resume_at
    assert g.setting == "billing.reserve_for_me"
    b = SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: None)
    assert b.gate().kind == "usage_unknown" and b.gate().setting is None


def test_pace_gate_kinds(cfg, tmp_path):
    g = _paced(cfg, tmp_path, 25, 10).gate()
    assert g.kind == "session_pace" and "billing.pace: even" in g.message and "25% used" in g.message
    assert g.setting == "billing.pace"
    g = _paced(cfg, tmp_path, 41, 10).gate()
    assert g.kind == "session_pace" and g.allowed == 0 and g.resume_at and g.setting == "billing.pace"
    g = _paced(cfg, tmp_path, 35, 0, resets=None).gate()
    assert g.kind == "session_pace" and g.setting == "billing.pace"


def test_api_gate_kinds(cfg, tmp_path):
    cfg.billing.per_day_usd = 1.0
    b = ApiBudget(cfg, Store(tmp_path / "db.sqlite"))
    assert b.gate().kind == "full"
    cfg.billing.per_day_usd = 0.0
    g = b.gate()
    assert g.allowed == 0 and g.kind == "api_cap" and "billing.per_day_usd" in g.message and g.resume_at
    assert g.setting == "billing.per_day_usd"


def test_api_month_cap_names_its_setting(cfg, tmp_path):
    cfg.billing.per_day_usd = 1.0
    cfg.billing.per_month_usd = 0.0
    g = ApiBudget(cfg, Store(tmp_path / "db.sqlite")).gate()
    assert g.allowed == 0 and g.kind == "api_cap" and g.setting == "billing.per_month_usd"
    assert "billing.per_month_usd" in g.message


def test_week_bands_default_and_custom(cfg, tmp_path):
    assert _weekly(cfg, tmp_path, 38, 14).gate().allowed == 0  # 24 ahead
    g = _weekly(cfg, tmp_path, 38, 14).gate()
    assert g.resume_at and g.resume_at <= _WEND and "24 ahead (limit +10)" in g.reason
    assert _weekly(cfg, tmp_path, 27, 20).gate().allowed == 1  # +7
    assert _weekly(cfg, tmp_path, 23, 20).gate().allowed == 3  # +3
    cfg.billing.pace_week_full, cfg.billing.pace_week_slow = 0.2, 0.3
    assert _weekly(cfg, tmp_path, 38, 20).gate().allowed == 3
    assert _weekly(cfg, tmp_path, 45, 20).gate().allowed == 1
    assert _weekly(cfg, tmp_path, 55, 20).gate().allowed == 0


def test_week_bands_config(tmp_path):
    from koi import config as config_mod
    f = tmp_path / "p.yaml"
    f.write_text("project:\n  name: x\n  repo: /tmp\nbilling:\n  pace_week_full: 0.02\n  pace_week_slow: 0.04\n")
    c = config_mod.load(f, with_secrets=False)
    assert (c.billing.pace_week_full, c.billing.pace_week_slow) == (0.02, 0.04)
    for bad in ("pace_week_full: 0.3\n  pace_week_slow: 0.1", "pace_week_full: -1", "pace_week_slow: true"):
        f.write_text(f"project:\n  name: x\n  repo: /tmp\nbilling:\n  {bad}\n")
        with pytest.raises(ValueError):
            config_mod.load(f, with_secrets=False)


def test_pace_lines(cfg):
    from koi.budget import pace_lines
    now = _WEND - dt.timedelta(seconds=WEEK_SECONDS * 0.86)
    u = usage.Usage(session=None, weeks=[usage.Window(38, _WEND), usage.Window(5, None)], subscription=True)
    assert pace_lines(u, cfg, now) == ["week: 38% used, 14% passed, 24 ahead (limit +10)"]


def test_status_text_shows_week_line(cfg, tmp_path):
    from koi import ops
    from koi.board import Board
    now = dt.datetime.now(dt.timezone.utc)
    resets = now + dt.timedelta(seconds=WEEK_SECONDS * 0.86)
    u = usage.Usage(session=None, weeks=[usage.Window(38, resets)], subscription=True)
    store = Store(tmp_path / "s.db")
    text = ops.status_text(cfg, store, Board(tmp_path / "board"), True, usage=u)
    assert "week 38% · stop · resets " in text


# --- T-298: Gate.numbers (comma style, for the "Slowed to A of M agents: <numbers>" wording) ------------------
def test_gate_numbers_for_each_slowdown_kind(cfg, tmp_path):
    g = _paced(cfg, tmp_path, 25, 10).gate()  # session pace, slightly ahead
    assert g.kind == "session_pace" and g.numbers == "session 25% used, 10% of the window passed"
    assert _paced(cfg, tmp_path, 41, 10).gate().numbers == "session 41% used, 10% of the window passed, goes on at +28"
    assert _paced(cfg, tmp_path, 35, 0, resets=None).gate().numbers == "session 35% used, reset time unknown"
    cfg.billing.max_parallel = 3
    g = _sub(cfg, tmp_path, 55, 20).gate()
    assert g.kind == "slow_band" and g.numbers.startswith("usage ") and "% line" in g.numbers
    g = _sub(cfg, tmp_path, 40, 71).gate()
    assert g.kind == "stop_line" and g.numbers.startswith("usage ") and "reached the" in g.numbers
    g = SubscriptionBudget(cfg, Store(tmp_path / "db2.sqlite"), fetch=lambda: None).gate()
    assert g.kind == "usage_unknown" and g.numbers


def test_gate_numbers_week_pace_has_ahead(cfg, tmp_path):
    from koi.budget import WEEK_SECONDS
    resets = _END
    now = resets - dt.timedelta(seconds=WEEK_SECONDS * 0.8)  # 20% of the week passed
    u = usage.Usage(session=usage.Window(1, now + dt.timedelta(hours=4)), weeks=[usage.Window(40, resets)],
                    subscription=True)
    cfg.billing.max_parallel = 3
    cfg.billing.pace = "even"
    g = SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: u, clock=lambda: now).gate()
    assert g.kind == "week_pace", g
    assert g.numbers.startswith("week 40% used, 20% of the week passed, 20 ahead (limit +")


def test_gate_windows_and_cause_t299(cfg, tmp_path):
    """T-299: every subscription gate carries its cause and one dict per window (used, passed, ahead, bands)."""
    g = _paced(cfg, tmp_path, 25, 10).gate()
    assert g.cause == "session_pace"
    s = next(w for w in g.windows if w["name"] == "session")
    assert (s["pct"], s["passed"], s["ahead"], s["full"], s["slow"]) == (25, 10, 15, 10, 30)
    assert next(w for w in g.windows if w["name"] == "week")["passed"] is None  # unknown reset
    assert _paced(cfg, tmp_path, 5, 10).gate().cause == ""  # full speed


def test_both_windows_pace_stricter_leads_other_in_also(cfg, tmp_path):
    # T-299: session 60% used one hour in (20% passed) and week 40% used at 2% passed: both pace
    g = _weekly(cfg, tmp_path, 40, 2, session=60).gate()
    assert g.allowed == 0 and g.cause == "week_pace"
    assert g.also and "session" in g.also and "week" not in g.also


def test_both_windows_over_the_line_names_the_later_reset(cfg, tmp_path):
    gate = _sub(cfg, tmp_path, session=95, week=92).gate()  # week resets days after the session
    assert gate.allowed == 0 and gate.window == "week" and gate.line == round((1 - cfg.billing.reserve_for_me) * 100)


def test_slow_band_covering_the_whole_line_with_no_window_left_does_not_crash(cfg, tmp_path):
    cfg.billing.slow_band = 1.0
    b = SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: usage.Usage(), clock=lambda: NOW)
    gate = b.gate()
    assert gate.allowed == 1 and gate.window == "" and gate.line is None


def test_pacing_that_ends_after_the_line_is_the_named_blocker(cfg, tmp_path):
    """T-377: session over the line (resets within hours) while the week is paced for days: the week holds koi."""
    g = _weekly(cfg, tmp_path, 60, 2, session=95, resets=_WEND).gate()
    assert g.allowed == 0 and (g.cause, g.window) == ("week_pace", "week")
    assert "session 95%" in g.also  # the other cause stays in the details
