"""Usage read from agents' own output, and runs that end on a usage limit (events copied from real runs)."""

import datetime as dt
import json

import pytest

from koi import live_usage, usage
from koi.budget import SubscriptionBudget
from koi.engine_parts.common import LIMIT_TEXT
from koi.executors import parse_stream_json
from koi.store import Store

from conftest import write_result
from engine_helpers import make_engine

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 23, 8, 55, tzinfo=UTC)
SESSION_END = dt.datetime(2026, 12, 23, 9, 20, tzinfo=UTC)
WEEK_END = dt.datetime(2026, 12, 29, 18, 0, tzinfo=UTC)
HIT = "You've hit your 5-hour limit · resets 9:20am (UTC)"


def event(session, week=0.22, status="allowed", session_end=SESSION_END, **more):
    end = session_end.timestamp()
    return {"type": "rate_limit_event", "rate_limit_info": {
        "status": status, "resetsAt": end, "rateLimitType": "five_hour", "isUsingOverage": False,
        "unifiedWindows": {"five_hour": {"utilization": session, "resetsAt": end, "status": status},
                           "seven_day": {"utilization": week, "resetsAt": WEEK_END.timestamp()}}, **more}}


def stream(path, *events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    return path


def budget(cfg, tmp_path, session, resets=SESSION_END, now=NOW, week=21.0):
    cfg.billing.pace, cfg.billing.reserve_for_me = "burst", 0.1
    u = usage.Usage(session=usage.Window(session, resets), weeks=[usage.Window(week, WEEK_END)], subscription=True)
    return SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: u, max_age_s=0, clock=lambda: now)


def test_agents_output_corrects_a_lagging_usage_read(cfg, tmp_path):
    b = budget(cfg, tmp_path, 83)
    assert b.gate().allowed > 0
    running = [stream(tmp_path / "run" / "stream.jsonl", event(0.87), {"type": "assistant"}, event(0.93))]
    b.watch("p", lambda: running)
    g = b.gate()
    assert (g.allowed, g.kind, g.window, g.resume_at) == (0, "stop_line", "session", SESSION_END)
    running.clear()  # the agent ended: its reading still counts until the window ends
    assert b.gate().allowed == 0


def test_a_reading_from_an_ended_window_is_ignored(cfg, tmp_path):
    later = SESSION_END + dt.timedelta(minutes=2)
    b = budget(cfg, tmp_path, 1, resets=SESSION_END + dt.timedelta(hours=5), now=later)
    b.note_live(live_usage.from_event(event(0.99)))
    assert b.usage().session.pct == 1


def test_a_new_window_seen_by_an_agent_replaces_the_old_reading(cfg, tmp_path):
    end = SESSION_END + dt.timedelta(hours=5)
    for resets in (SESSION_END, None):  # `/usage` still shows the old window, or no reset time yet
        b = budget(cfg, tmp_path, 100 if resets else 0, resets=resets, now=SESSION_END + dt.timedelta(minutes=2))
        b.note_live(live_usage.from_event(event(0.02, session_end=end)))
        assert (b.usage().session.pct, b.usage().session.resets) == (2, end)


def test_two_open_windows_that_differ_are_not_mixed(cfg, tmp_path):
    b = budget(cfg, tmp_path, 10, resets=SESSION_END + dt.timedelta(hours=2))
    b.note_live(live_usage.from_event(event(0.95)))
    assert b.usage().session.pct == 10


def test_unreadable_usage_stays_unknown_and_a_closed_store_is_skipped(cfg, tmp_path):
    closed = Store(tmp_path / "gone.sqlite")
    closed.db.close()
    b = budget(cfg, tmp_path, 83)
    b.watch("gone", lambda: closed.active_runs())
    assert b.usage().session.pct == 83
    b.fetch = lambda: None
    b.note_live(live_usage.from_event(event(0.5)))
    assert b.gate().kind == "usage_unknown"


def test_pause_never_ends_in_the_past(cfg, tmp_path):
    b = budget(cfg, tmp_path, 100, now=SESSION_END + dt.timedelta(seconds=5))
    assert b.gate().resume_at == SESSION_END + dt.timedelta(seconds=65)


def test_read_tail_survives_partial_and_odd_lines(tmp_path):
    p = stream(tmp_path / "s.jsonl", event(0.4))
    with p.open("a") as f:
        f.write('{"type": "rate_limit_event", "rate_limit_info": []}\n{"type":"rate_limit_event","rate_li')
    assert live_usage.read_tail(p).windows["session"].pct == 40
    assert live_usage.read_tail(tmp_path / "missing") is None


@pytest.mark.parametrize("result,events,hit", [
    ({"is_error": True, "result": HIT, "api_error_status": 429}, [], True),
    ({"is_error": True, "result": "in another language"}, [event(1, status="rejected")], True),
    ({"is_error": True, "result": "boom"}, [event(1, status="rejected", isUsingOverage=True)], False),
    ({"is_error": True, "result": "boom"}, [event(0.95, status="allowed_warning")], False),
    ({"is_error": False, "result": "ok"}, [event(1, status="rejected")], False),
])
def test_limit_hit_from_claudes_own_signal(tmp_path, result, events, hit):
    p = stream(tmp_path / "s.jsonl", *events, {"type": "result", "subtype": "success", **result})
    assert parse_stream_json(p).limit_hit is hit


def test_limit_wording():
    assert LIMIT_TEXT.search(HIT) and LIMIT_TEXT.search("You've hit your weekly limit")
    assert not LIMIT_TEXT.search("the tests hit an error")


def test_run_that_hits_the_limit_is_not_a_failed_attempt(cfg):
    """2026-12-23: every ticket burned its attempts in seconds while `/usage` still said 83%."""
    end = dt.datetime.now(UTC).replace(microsecond=0) + dt.timedelta(minutes=40)

    def limited(role, spec):
        write_result(spec, {"status": "success"}, is_error=True, text=HIT)
        p = spec.workdir / "out" / "stream.jsonl"
        p.write_text(json.dumps(event(1, status="rejected", session_end=end)) + "\n" + p.read_text())

    e = make_engine(cfg, limited)  # FixedBudget: knows no reset time and sees nothing wrong
    t = e.board.create("Hits limit")
    e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert (t.status, t.origin) == ("in_progress", "backlog") and int(t.meta.get("attempts") or 0) == 0
    assert e.store.runs(t.id)[0]["outcome"] == "limit"
    assert e.paused_until() == end
    e.tick()
    assert len(e.runner.started) == 1
