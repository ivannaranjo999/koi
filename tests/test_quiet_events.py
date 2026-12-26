"""Repeated events are written once until they change or an hour passes (T-359)."""
import datetime as dt

from koi import quiet_events
from koi.budget import Gate
from koi.store import Store
from test_engine import make_engine

NOW = dt.datetime(2026, 12, 25, 12, 0, tzinfo=dt.timezone.utc)
PACE = "session {}% used but {}% of the session has passed: pacing to 1 agent"


def msgs(store, kind="budget"):
    return [r["message"] for r in store.events_of_kind(kind)][::-1]


def test_same_key_once_until_changed_or_an_hour(cfg):
    s = Store(cfg.db_path)
    put = lambda key, minutes: quiet_events.event(s, "k", key, f"{key}@{minutes}", now=NOW + dt.timedelta(minutes=minutes))  # noqa: E731
    assert put("a", 0) and not put("a", 59) and put("a", 60) and put("b", 61) and put("a", 62)
    assert msgs(s, "k") == ["a@0", "a@60", "b@61", "a@62"]


def test_slots_forget_and_unreadable_state(cfg):
    s = Store(cfg.db_path)
    assert quiet_events.event(s, "k", "a", "m") and quiet_events.event(s, "k", "a", "m", slot="x")
    quiet_events.forget(s, "k", "x")
    assert quiet_events.event(s, "k", "a", "m", slot="x") and not quiet_events.event(s, "k", "a", "m")
    for bad in ("nonsense", "[]", '{"key": "a", "ts": "2026-12-25T12:00:00"}'):
        s.set("quiet:k", bad)
        assert quiet_events.event(s, "k", "a", "m", now=NOW)


def test_numbers_and_times_do_not_count():
    f = quiet_events.without_numbers
    assert f("session 36% (resets 2026-12-25T02:59+00:00)") == f("session 7.5% (resets 2026-12-26T11:00+00:00)")
    assert f("session 36%") != f("week 36%")


def test_pacing_event_only_when_the_reason_changes(cfg):
    e = make_engine(cfg, lambda role, spec: None)
    for used in (40, 41, 42):
        e.note_gate(Gate(1, PACE.format(used, 20), kind="session_pace"))
    assert msgs(e.store) == [PACE.format(40, 20)]
    assert len([d for d in e.store.decisions() if d["kind"] == "pacing"]) == 1
    again = make_engine(cfg, lambda role, spec: None)  # a restart does not repeat it
    again.note_gate(Gate(1, PACE.format(43, 21), kind="session_pace"))
    assert len(msgs(e.store)) == 1
    e.note_gate(Gate(1, "usage unknown: running 1 agent at a time to be safe", kind="usage_unknown"))
    e.note_gate(Gate(2, "usage session 3%", kind="full"))
    e.note_gate(Gate(3, "usage session 4%", kind="full"))  # another number of agents is a change
    assert len(msgs(e.store)) == 4


def test_tool_cap_once_until_it_opened(cfg, monkeypatch):
    from koi import budget
    e = make_engine(cfg, lambda role, spec: None)
    t = e.board.create("x")
    gate = {"g": Gate(0, "codex: daily cap reached ($5.10 of $5.00)")}
    monkeypatch.setattr(budget, "tool_gate", lambda *a, **k: gate["g"])
    closed = gate["g"]
    assert not e._tool_open(t, "codex")
    gate["g"] = Gate(0, "codex: daily cap reached ($5.30 of $5.00)")
    assert not e._tool_open(t, "codex") and len(msgs(e.store)) == 1
    gate["g"] = Gate(2, "codex: within limits")
    assert e._tool_open(t, "codex")
    gate["g"] = closed
    assert not e._tool_open(t, "codex") and len(msgs(e.store)) == 2
