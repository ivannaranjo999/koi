"""T-652: the Speed box's table says when koi starts again; a sentence only says what the table cannot."""

import datetime as dt

import pytest

from koi import speed, speed_note, usage
from koi.budget import SubscriptionBudget
from koi.store import Store
from koi.views import why

UTC = dt.timezone.utc
T0 = dt.datetime.now(UTC).replace(microsecond=0)
DAY = dt.timedelta(days=1)


def budget(cfg, tmp_path, week, ends=T0 + 5 * DAY):
    cfg.billing.pace, cfg.billing.reserve_for_me = "even", 0.1
    reading = usage.Usage(weeks=[usage.Window(week, ends)], subscription=True)
    return SubscriptionBudget(cfg, Store(tmp_path / "global.db"), fetch=lambda: reading, clock=lambda: T0)


@pytest.mark.parametrize("week", [50.0, 95.0])  # pacing, the stop line
def test_the_column_is_the_end_of_the_pause(cfg, tmp_path, week):
    gate = budget(cfg, tmp_path, week).gate()
    assert gate.allowed == 0 and gate.windows[0]["again"] == gate.resume_at.isoformat()


@pytest.mark.parametrize("week", [1.0, 33.0])  # full speed, slowed
def test_a_window_that_does_not_hold_koi_has_no_time(cfg, tmp_path, week):
    row = budget(cfg, tmp_path, week).gate().windows[0]
    assert row["state"] in ("ok", "slow") and row["again"] is None
    assert why.window_table([row]).splitlines()[1].split()[-3:-2] == ["-"]


def test_an_unknown_reset_is_unknown(cfg, tmp_path):
    row = budget(cfg, tmp_path, 95.0, ends=None).gate().windows[0]
    assert row["again"] is None and " unknown " in why.window_table([row])


END = (T0 + DAY).isoformat()
HOLDS = {"name": "week", "state": "stop", "again": END}
SLOW = {"name": "week", "state": "slow", "again": None}
OK = {"name": "week", "state": "ok", "again": None}
GATE = {"message": "m", "kind": "week_pace", "cause": "week_pace", "allowed": 1, "max": 2}
PAUSE = {"by": "week_pace", "cause": "week_pace", "until": END, "window": "week"}


def info(windows, gate=None, **kw):
    return speed.speed_info({**(gate or {}), "windows": windows}, running=1, mx=2, raw=True, **kw)


def test_no_sentence_when_the_table_explains():
    assert info([SLOW], GATE)["note"] == []
    assert info([HOLDS], pause=PAUSE)["note"] == []
    assert speed.speed_info({"windows": [OK]}, running=2, mx=2)["note"] == []


@pytest.mark.parametrize("windows,gate,kw,said", [
    ([OK], None, {"paused": True}, "Paused by you."),
    ([OK], {**GATE, "kind": "api_cap", "cause": "api_cap"}, {}, "API budget"),
    ([OK], {**GATE, "kind": "usage_unknown", "cause": "unknown_usage"}, {}, "cannot read"),
    ([OK], None, {"same_file": 2}, "2 tickets wait for files in use."),
    ([OK], None, {"held": [{"code": "tool_gate", "text": "codex: limit", "count": 1}]}, "1 ticket waits"),
    ([], GATE, {}, "week usage ahead of pace"),
])
def test_one_sentence_for_what_the_table_cannot_show(windows, gate, kw, said):
    note = info(windows, gate, **kw)["note"]
    assert len(note) == 1 and said in note[0]


def test_no_window_details_at_full_speed():
    assert speed.speed_info(None, running=2, mx=2)["note"] == [speed_note.NO_WINDOWS]


def test_a_refused_run_keeps_the_sentence_with_its_end():
    later = (T0 + 2 * DAY).isoformat()
    for windows in ([OK], [HOLDS]):  # /usage shows room, or an earlier time
        note = info(windows, pause={**PAUSE, "by": "unknown_usage", "cause": "unknown_usage", "until": later})["note"]
        assert len(note) == 1 and "Resuming" in note[0]


def test_a_second_cause_outside_the_table_stays():
    assert info([SLOW], GATE, same_file=1)["note"] == ["1 ticket waits for files in use."]
