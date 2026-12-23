"""Merge- and release-side queue reasons (T-330): every ready_to_merge ticket says why it is not merged."""

import json

from test_engine import happy_agent, make_engine


def _snap(e):
    e.reasons.clear()
    e.save_queue_snapshot()
    return json.loads(e.store.get("queue"))


def _codes(snap, tid):
    return [r["code"] for g in snap["waiting"] for en in g["entries"] if en["id"] == tid
            for r in en["reasons"] if r["blocks"] == "merge"]


def _ready(e, title="A", **kw):
    return e.board.create(title, status="ready_to_merge", branch=f"koi/{title}", **kw)


def test_auto_merge_off(cfg):
    cfg.git.auto_merge = False
    e = make_engine(cfg, happy_agent)
    t = _ready(e)
    s = _snap(e)
    assert s["unexplained"] == [] and _codes(s, t.id) == ["auto_merge_off"]


def test_ships_with_partner_not_ready(cfg):
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    p = e.board.create("P", status="review")
    t = _ready(e, ships_with=[p.id])
    s = _snap(e)
    assert t.id not in s["unexplained"] and _codes(s, t.id) == ["ships_with"]
    r = next(r for g in s["waiting"] for en in g["entries"] if en["id"] == t.id for r in en["reasons"])
    assert r["data"]["partners"] == [p.id]


def test_merge_in_flight_and_lane(cfg):
    cfg.git.auto_merge = True
    cfg.limits.max_background = 1
    e = make_engine(cfg, happy_agent)
    a, b = _ready(e, "A"), _ready(e, "B")
    e._merges[a.id] = {"members": [a.id]}
    s = _snap(e)
    assert s["unexplained"] == []
    assert _codes(s, a.id) == ["merge_check"]
    assert _codes(s, b.id) == ["merge_slots"]
    e._merges.clear()
    e._landing = a.id
    s = _snap(e)
    assert _codes(s, a.id) == ["merge_lane"] and _codes(s, b.id) == ["merge_lane"]


def _merge_reason(snap, tid):
    return next(r for g in snap["waiting"] for en in g["entries"] if en["id"] == tid
                for r in en["reasons"] if r["blocks"] == "merge")


def test_overloaded_machine_is_not_called_a_full_merge_slot(cfg, monkeypatch):
    """T-410: below limits.max_background the load holds the merge; at the cap the setting is named."""
    cfg.git.auto_merge = True
    cfg.limits.max_background = 2
    e = make_engine(cfg, happy_agent)
    a, b, c = (_ready(e, n) for n in "ABC")
    e._merges[a.id] = {"members": [a.id]}
    monkeypatch.setattr("os.getloadavg", lambda: (1e6, 0.0, 0.0))
    r = _merge_reason(_snap(e), c.id)
    assert r["code"] == "merge_load"
    assert r["text"] == f"{a.id} already merging and the machine is overloaded"
    e._merges[b.id] = {"members": [b.id]}
    r = _merge_reason(_snap(e), c.id)
    assert r["code"] == "merge_slots"
    assert r["text"] == f"no free merge slot, 2/2 in use: {a.id}, {b.id} (limits.max_background)"
    assert r["data"]["setting"] == "limits.max_background"


def test_parked_for_resolver(cfg):
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    a = _ready(e)
    e._parked_merge[a.id] = {"why": "conflict"}
    s = _snap(e)
    assert s["unexplained"] == [] and _codes(s, a.id) == ["parked_resolver"]


def test_merge_retry_fallback(cfg):
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    a = _ready(e)
    assert _codes(_snap(e), a.id) == ["merge_retry"]


def test_release_hold_is_global_and_does_not_leak_to_start(cfg):
    e = make_engine(cfg, happy_agent)
    e.store.set("unreleased_tickets", json.dumps(["T-001"]))
    e.store.set("release_last_decision", json.dumps({"at": "x", "action": "wait", "reason": "docs only",
                                                     "blocked": True}))
    s = _snap(e)
    assert [r["code"] for r in s["release"]] == ["release_wait"]
    assert s["release"][0]["blocks"] == "release" and s["release"][0]["tickets"] == []
    assert s["now"]["limit"] is None


def test_unexplained_when_no_merge_reason_at_all(cfg):
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    a = _ready(e)
    e._merge_holds = lambda: None
    assert _snap(e)["unexplained"] == [a.id]


def test_release_in_flight_and_failed(cfg):
    e = make_engine(cfg, happy_agent)
    e.store.set("unreleased_tickets", json.dumps(["T-001"]))
    e._merges["T-002"] = {"members": ["T-002"]}
    e.store.set("release_failed_at", "2026-12-19T10:00:00")
    e.store.set("release_failed_msg", "boom")
    s = _snap(e)
    codes = [r["code"] for r in s["release"]]
    assert "release_merge_in_flight" in codes and "release_failed" in codes
    assert all(r["blocks"] == "release" for r in s["release"])
