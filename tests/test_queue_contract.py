"""The queue reason contract (T-329): every held ticket is explained in the per-tick snapshot."""

import json

import pytest

from koi import queue
from test_engine import FixedBudget, happy_agent, make_engine
from workflows import old_roles


def _snap(e):
    return json.loads(e.store.get("queue"))


def _codes(snap):
    out = {}
    for g in snap["waiting"]:
        for en in g["entries"]:
            out.setdefault(en["id"], []).extend(r["code"] for r in en["reasons"])
    return out


def _wide(cfg, n=3):
    cfg.billing.max_parallel = n
    cfg.roles["builder"].max_parallel = n


def s_paused(cfg):
    e = make_engine(cfg, happy_agent)
    e.board.create("A", status="planned", role="programmer")
    e.store.set("paused", "1")
    return e, "paused"


def s_usage(cfg):
    e = make_engine(cfg, happy_agent, FixedBudget(0))
    e.board.create("A", status="planned", role="programmer")
    return e, "usage_gate"


def s_depends(cfg):
    e = make_engine(cfg, happy_agent)
    a = e.board.create("A", status="backlog")
    e.board.create("B", status="planned", role="programmer", depends_on=[a.id])
    return e, "depends_on"


def s_needs_human(cfg):
    e = make_engine(cfg, happy_agent)
    e.board.create("A", status="needs_human")
    return e, "status:needs_human"


def s_role_limit(cfg):
    _wide(cfg)
    cfg.roles["builder"].max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    for n in "AB":
        e.board.create(n, status="planned", role="programmer")
    return e, "role_limit"


def s_wip_full(cfg):
    _wide(cfg)
    cfg.limits.max_merging = 0
    cfg.git.auto_merge = False
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    e.board.create("M", status="ready_to_merge", role="programmer")
    e.board.create("A", status="planned", role="programmer")
    return e, "wip_full"


def s_same_files(cfg):
    _wide(cfg, 4)
    cfg.limits.max_same_file = 1
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    for n in "AB":
        e.board.create(n, status="planned", role="programmer", touches=["src/a.py"])
    return e, "same_files"


def s_plan_ahead(cfg):
    cfg.workflow = old_roles()
    cfg.limits.plan_ahead = 1
    cfg.roles["programmer"].max_parallel = 0
    cfg.billing.max_parallel = 3
    cfg.roles["planner"].max_parallel = 3
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    for i in range(3):
        e.board.create(f"Idea {i}", status="backlog")
    return e, "plan_ahead"


def s_no_slot(cfg):
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    for n in "AB":
        e.board.create(n, status="planned", role="programmer")
    return e, "no_slot"


def s_check(cfg):
    cfg.workflow = old_roles()
    e = make_engine(cfg, happy_agent)
    t = e.board.create("A", status="testing", role="tester")
    e.store.set(f"check:{t.id}", json.dumps({"after": 9e12}))
    e._checks.add(t.id)
    return e, "check_running"


def s_check_retry(cfg):
    cfg.workflow = old_roles()
    e = make_engine(cfg, happy_agent)
    t = e.board.create("A", status="testing", role="tester")
    e.store.set(f"check:{t.id}", json.dumps({"after": 9e12}))
    return e, "check_retry"


def s_check_waiting(cfg):
    cfg.workflow = old_roles()
    e = make_engine(cfg, happy_agent)
    t = e.board.create("A", status="testing", role="tester")
    e.store.set(f"check:{t.id}", json.dumps({"after": 0}))
    e._refreshing[t.id] = {}  # its branch is being updated: the check starts later
    return e, "check_waiting"


SCENARIOS = [s_paused, s_usage, s_depends, s_needs_human, s_role_limit, s_wip_full, s_same_files,
             s_plan_ahead, s_no_slot, s_check, s_check_retry, s_check_waiting]


@pytest.mark.parametrize("build", SCENARIOS, ids=lambda f: f.__name__[2:])
def test_every_hold_is_explained(cfg, build):
    e, code = build(cfg)
    e.tick()
    snap = _snap(e)
    assert snap["unexplained"] == []
    seen = {c for cs in _codes(snap).values() for c in cs}
    seen |= {r["code"] for g in snap["stages"] for r in g["gates"]}
    seen |= {r["code"] for en in snap["running"] for r in en["reasons"]}
    assert code in seen, (code, seen)


def test_forgotten_hold_is_unexplained(cfg, monkeypatch):
    e, _ = s_role_limit(cfg)
    monkeypatch.setattr(type(e), "_hold", lambda self, *a, **k: None)
    e.tick()
    assert _snap(e)["unexplained"] != []


def test_snapshot_shape_and_rank(cfg):
    e, _ = s_no_slot(cfg)
    e.tick()
    snap = _snap(e)
    assert [r["id"] for r in snap["running"]] == ["T-1"]
    assert snap["now"]["agents_used"] == 1 and snap["now"]["agents_max"] == 1
    entry = snap["waiting"][0]["entries"][0]
    assert entry["id"] == "T-2" and entry["rank"] == 2
    assert entry["lost_to"]["part"] == "number" and entry["lost_to"]["ticket"] == "T-1"
    assert "P3" in entry["tags"], entry["tags"]


def test_snapshot_error_never_stops_the_tick(cfg, monkeypatch):
    e, _ = s_no_slot(cfg)
    monkeypatch.setattr(queue, "snapshot", lambda *a, **k: 1 / 0)
    e.tick()
    assert e.store.active_runs()  # the start still happened
    assert any(ev["kind"] == "queue_error" for ev in e.store.events(limit=50))


def test_unknown_code_gets_generic_info():
    assert queue.info("brand_new").group == "other"
    r = queue.Reason.from_dict(queue.Reason("brand_new", "x", ["T-1"]).to_dict())
    assert r.code == "brand_new" and r.tickets == ["T-1"]
    c = queue.TickReasons()
    c.add("a", "x")
    c.add("b", "y", ["T-1"])
    c.add("b", "y", ["T-1"])
    assert [r.code for r in c.for_ticket("T-1")] == ["b", "a"] and len(c.all()) == 2
    c.clear()
    assert c.all() == []


def test_paused_tick_keeps_no_stale_rank(cfg):
    e, _ = s_no_slot(cfg)
    e.tick()
    assert any(en["rank"] for g in _snap(e)["waiting"] for en in g["entries"])
    e.store.set("paused", "1")
    e.tick()
    snap = _snap(e)
    assert all(en["rank"] is None for g in snap["waiting"] for en in g["entries"])
