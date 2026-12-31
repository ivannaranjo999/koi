"""T-377: the one short headline, same string everywhere, never a window that is not the cause."""
import datetime as dt
import re

import pytest

from koi import limit_reasons, pause, reason, speed, times
from koi.speed import speed_info

CASES = [
    ("paused", {}, "Paused by you."),
    ("usage_line", {"window": "week", "line": 90, "stop": True, "until": "Tue 19:00"},
     "Paused: week usage over 90%. Resuming Tue 19:00."),
    ("usage_line", {"window": "session", "line": 85, "stop": True}, "Paused: session usage over 85%."),
    ("usage_line", {"window": "week", "line": 90, "running": 1, "mx": 2},
     "1 of 2 agents: week usage near the 90% line. Full speed after it resets."),
    ("week_pace", {"stop": True, "until": "Tue 19:00"}, "Paused: week usage ahead of pace. Resuming Tue 19:00."),
    ("week_pace", {"running": 1, "mx": 2}, "1 of 2 agents: week usage ahead of pace. Full speed when it catches up."),
    ("session_pace", {"stop": True, "until": "Mon 10:00"}, "Paused: session usage ahead of pace. Resuming Mon 10:00."),
    ("unknown_usage", {"stop": True}, "Paused: koi cannot read your usage."),
    ("unknown_usage", {"running": 1, "mx": 2}, "1 of 2 agents: koi cannot read your usage."),
    ("api_cap", {"stop": True, "until": "Tue 00:00"}, "Paused: API budget reached. Resuming Tue 00:00."),
    ("usage_pause", {"until": "Tue 19:00", "stop": True}, "Paused for usage. Resuming Tue 19:00."),
    ("usage_line", {"stop": True, "until": "Tue 19:00"}, "Paused: usage limit reached. Resuming Tue 19:00."),
    ("same_file_cap", {"running": 1, "mx": 2, "same_file": 4}, "1 of 2 agents: 4 tickets wait for files in use."),
    ("held", {"running": 0, "mx": 2, "ready": 3}, "0 of 2 agents: 3 ready tickets wait. See koi get tickets."),
    ("held", {"running": 0, "mx": 2, "ready": 1}, "0 of 2 agents: 1 ready ticket waits. See koi get tickets."),
    ("same_file_cap", {"running": 1, "mx": 2, "same_file": 1}, "1 of 2 agents: 1 ticket waits for files in use."),
    ("no_work", {"running": 1, "mx": 2}, "1 of 2 agents: no ready work."),
    ("full", {"running": 2, "mx": 2}, "Full speed: 2 of 2 agents."),
]


MAX_LEN = 80  # a headline never needs more


@pytest.mark.parametrize("cause,kw,want", CASES)
def test_sentences_short_and_flat(cause, kw, want):
    got = reason.short(cause, **kw)
    assert got == want
    assert len(got) <= MAX_LEN and "(" not in got


def _gate(window, line=90, allowed=0, kind="stop_line", resume="2026-12-29T19:00:00+00:00"):
    return {"kind": kind, "allowed": allowed, "max": 2, "message": "long", "numbers": "session 6%, week 90%",
            "resume_at": resume, "window": window, "line": line, "running": 0, "cause": "usage_line",
            "also": "session 6% (resets Mon 18:10)"}


def test_usage_line_pause_names_only_the_cause_window():
    info = speed_info(_gate("week"), running=0, mx=2)
    assert info["text"] == f"Paused: week usage over 90%. Resuming {times.local('2026-12-29T19:00:00+00:00')}."
    assert "session" not in info["text"] and "6%" not in info["text"]
    assert "session 6%" in info["detail"]  # the numbers stay in the details
    assert speed.speed_sentence(_gate("week"), running=0, mx=2) == info["text"]


def test_week_pacing_slowdown_has_no_session():
    gi = {**_gate("week", allowed=1, kind="week_pace", resume=None), "cause": "week_pace"}
    assert speed_info(gi, running=1, mx=2)["text"] == \
        "1 of 2 agents: week usage ahead of pace. Full speed when it catches up."


def test_old_state_without_window_or_line_still_renders():
    gi = {"kind": "stop_line", "allowed": 0, "max": 2, "message": "x", "resume_at": None, "running": 0}
    assert speed_info(gi, running=0, mx=2)["text"] == "Paused: usage limit reached."
    old = {"by": "usage_line", "cause": "usage_line", "until": None, "numbers": ""}
    assert pause.pause_text(old) == "Paused: usage limit reached."
    assert not re.search(r"\([^)]*\(", pause.pause_text(old))


@pytest.mark.parametrize("code", sorted(set(limit_reasons._TIER) | set(limit_reasons.SETTING)))
def test_every_limit_has_a_short_headline(code):
    main = limit_reasons.summary([{"code": code, "role": "programmer", "used": 12, "limit": 12, "count": 120,
                                   "setting": "x.y", "text": "long text (x.y)"}])
    got = reason.limit(main, 10, 12)
    assert got.startswith("10 of 12 agents: ") and got.endswith(".")
    assert len(got) <= MAX_LEN and "(" not in got


def test_limit_wording():
    assert reason.limit({"code": "wip_full", "label": "Merging limit", "count": 5}, 3, 5) == \
        "3 of 5 agents: merging limit, 5 tickets wait."
    assert reason.limit({"code": "docker_gate", "label": "Docker unavailable", "count": 0}, 0, 5) == \
        "0 of 5 agents: Docker unavailable."
    assert reason.limit({"code": "same_files", "label": "Same-file cap", "count": 4}, 1, 2) == \
        "1 of 2 agents: 4 tickets wait for files in use."
    assert reason.limit({"code": "tool_gate", "label": "Tool budget reached", "count": 1}) == \
        "Tool budget reached, 1 ticket waits."
