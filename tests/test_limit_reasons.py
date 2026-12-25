"""T-410: every wait names the limit that causes it, with its setting, and every surface names the same one."""

import json
import threading

from engine_helpers import FixedBudget, happy_agent, make_engine
from koi import limit_reasons, ops, queue, speed, textfmt
from koi.budget import Gate
from koi.supervisor import Supervisor


def _engine(cfg, slots=5, budget=None, **roles):
    cfg.billing.max_parallel = slots
    for role, n in roles.items():
        cfg.roles[role].max_parallel = n
    return make_engine(cfg, happy_agent, budget or FixedBudget(slots))


def _snap(e):
    return json.loads(e.store.get("queue"))


def _group(snap, code):
    return next(g for g in snap["waiting"] if g["code"] == code)


def _code_of(snap, tid):
    return next(g["code"] for g in snap["waiting"] for x in g["entries"] if x["id"] == tid)


def _facts(e):
    return e._solo_supervisor().speed_facts()


def _sentence(e):
    f = _facts(e)
    return ops.speed_sentence(None, f["running"], f["max"], ready=f["ready"], held=f["held"])


def _role_limited(cfg):
    cfg.limits.plan_ahead = 50
    e = _engine(cfg, planner=1, programmer=2)
    for i in range(4):
        e.board.create(f"Idea {i}", status="backlog")
    for i in range(4):
        e.board.create(f"Build {i}", status="planned", role="programmer")
    e.tick()
    assert len(e.store.active_runs()) == 3
    return e


def test_status_names_the_role_limits(cfg):
    e = _role_limited(cfg)
    line = _sentence(e)
    assert line == "3 of 5 agents: role limits, 5 tickets wait."
    info = ops.speed_info(None, 3, 5, held=_facts(e)["held"])
    assert info["cause"] == "role_limit"
    assert info["detail"].startswith("Role limits: planner 1/1, programmer 2/2 (roles.<role>.max_parallel); 5 tickets wait")
    assert info["settings"] == ["roles.planner.max_parallel", "roles.programmer.max_parallel", "billing.max_parallel"]


def test_every_surface_names_the_same_limit(cfg, monkeypatch):
    monkeypatch.setattr(textfmt, "width", lambda: 200)  # the wording, not how the table wraps it
    e = _role_limited(cfg)
    short, want = "3 of 5 agents: role limits, 5 tickets wait.", "Role limits: planner 1/1, programmer 2/2 (roles.<role>.max_parallel)"
    snap = _snap(e)
    assert snap["now"]["limit"]["text"] == short and snap["now"]["limit"]["detail"] == want
    assert _group(snap, "role_limit")["summary"] == want
    assert "fewer agents: role limit" in ops.status_text(cfg, e.store, e.board, True, speed=_facts(e))
    text = queue.render_text(snap)
    assert text.splitlines()[0] == "agents ###-- 3/5  waits: role limit"
    assert want not in text and "when a planner run ends / when a programmer run ends" in text  # setting: `koi why`


def test_check_waits_for_the_check_slot_not_an_agent(cfg, request):
    cfg.limits.max_checks = 1
    e = _engine(cfg)
    a, b = (e.board.create(n, status="testing", role="tester") for n in "AB")
    for t in (a, b):
        e.store.set(f"check:{t.id}", json.dumps({"sha": "x", "tree": "y", "cmd": "true", "tries": 0, "after": 0}))
    e._checks.add(a.id)
    done = threading.Event()
    request.addfinalizer(done.set)
    e.background.submit(f"check:{a.id}", lambda: done.wait(30), ticket_id=a.id)
    e.tick()
    snap = _snap(e)
    assert [r["id"] for r in snap["running"]] == [a.id] and snap["now"]["agents_used"] == 0
    g = _group(snap, "check_slot")
    assert [x["id"] for x in g["entries"]] == [b.id]
    assert g["entries"][0]["reasons"][0]["text"] == f"no free check slot, 1/1 in use: {a.id} (limits.max_checks)"
    line = _sentence(e)
    assert line == "0 of 5 agents: check slot, 1 ticket waits."
    e.store.set("paused", "1")  # checks run while koi is paused, so the slot stays the reason
    e.tick()
    assert _code_of(_snap(e), b.id) == "check_slot"


def test_no_slot_names_the_agent_total(cfg):
    e = _engine(cfg, slots=1, planner=1, programmer=2)
    for n in "AB":
        e.board.create(n, status="planned", role="programmer")
    e.tick()
    g = _group(_snap(e), "no_slot")
    assert g["summary"] == "Agent limit: 1/1 (billing.max_parallel)"
    assert _snap(e)["now"]["limit"]["text"] == "1 of 1 agents: all slots are busy."
    assert "all 1 agent slots are busy (billing.max_parallel)" in g["entries"][0]["reasons"][0]["text"]


def test_role_limit_is_not_blamed_when_the_candidate_itself_had_no_slot(cfg):
    """Slots full with a planner: no programmer runs, so the programmer limit holds nobody."""
    e = _engine(cfg, slots=1, planner=1, programmer=1)
    e.board.create("Idea", status="backlog", priority=1)
    e.tick()
    assert [r["role"] for r in e.store.active_runs()] == ["planner"]
    a, b = (e.board.create(n, status="planned", role="programmer") for n in "AB")
    e._solo_supervisor().schedule()
    e.save_queue_snapshot()
    snap = _snap(e)
    assert _code_of(snap, a.id) == _code_of(snap, b.id) == "no_slot" and snap["unexplained"] == []


def test_usage_slowdown_is_not_called_a_busy_slot(cfg):
    e = _engine(cfg, slots=5, budget=FixedBudget(1), programmer=3)
    a, b = (e.board.create(n, status="planned", role="programmer") for n in "AB")
    e.tick()
    snap = _snap(e)
    assert len(e.store.active_runs()) == 1 and _code_of(snap, b.id) == "usage_slow"


def test_failed_start_is_not_called_a_busy_slot(cfg, monkeypatch):
    e = _engine(cfg, programmer=3)
    a = e.board.create("A", status="planned", role="programmer")
    monkeypatch.setattr(e, "try_start", lambda *x, **k: False)
    e.tick()
    snap = _snap(e)
    assert _code_of(snap, a.id) == "start_retry"
    assert snap["now"]["limit"] is None  # a retry is no limit
    line = _sentence(e)
    assert line == "0 of 5 agents: 1 ready ticket waits. See koi ls."
    assert "start_retry" not in [h["code"] for h in _facts(e)["held"]]


def test_merge_slot_and_merging_limit_name_their_setting():
    assert limit_reasons.reason("wip_full", 3, 2)["text"].endswith("limit 2 (limits.max_merging)")


GATE = {"kind": "week_pace", "allowed": 3, "max": 5, "message": "Slowed", "numbers": "week 38% used", "cause": "week_pace"}
HELD = [{"code": "role_limit", "project": "", "role": "planner", "used": 1, "limit": 1,
         "setting": "roles.planner.max_parallel", "text": "", "count": 4}]


def test_gate_leads_only_when_its_agents_are_used_up():
    assert ops.speed_info(GATE, running=3, mx=5, held=HELD)["cause"] == "week_pace"
    info = ops.speed_info(GATE, running=1, mx=5, held=HELD)
    assert info["cause"] == "role_limit" and "roles.planner.max_parallel" in info["detail"]
    assert ops.speed_info(None, running=5, mx=5, held=HELD)["cause"] == "full"
    assert ops.speed_info(None, running=1, mx=5, held=HELD, paused=True)["cause"] == "paused"


def test_main_limit_and_the_others():
    same = {"code": "same_files", "role": "", "used": None, "limit": None, "setting": "limits.max_same_file",
            "text": "x", "count": 9}
    check = {"code": "check_slot", "role": "", "used": 1, "limit": 1, "setting": "limits.max_checks", "text": "", "count": 99}
    info = ops.speed_info(None, 1, 5, held=HELD + [check])
    assert info["cause"] == "role_limit" and "also check slot" in info["detail"]  # a check holds no agent
    assert ops.speed_info(None, 1, 5, held=HELD + [same])["cause"] == "same_file_cap"
    assert limit_reasons.summary([]) is None and limit_reasons.summary(None) is None  # old state.json


def test_projects_are_named_when_koi_runs_several(cfg):
    e = _role_limited(cfg)
    facts = limit_reasons.held(e.reasons.all(), "alpha")
    assert limit_reasons.summary(facts)["text"].startswith("Role limits: alpha planner 1/1, alpha programmer 2/2")
    assert Supervisor.solo(e).speed_facts()["held"][0]["project"] == ""


def test_waiting_for_an_mcp_server_is_named(cfg, monkeypatch):
    e = _engine(cfg)
    a = e.board.create("A", status="planned", role="programmer")
    monkeypatch.setattr(e, "_stage_mcp_names", lambda stage: ["docs"])
    monkeypatch.setattr(e, "_mcp_probe_submit", lambda *x: True)
    e.tick()
    g = _group(_snap(e), "mcp_wait")
    assert g["entries"][0]["id"] == a.id and "MCP server docs" in g["entries"][0]["reasons"][0]["text"]


def test_usage_slowdown_has_the_same_headline_in_queue_and_status(cfg):
    gate = Gate(1, "week ahead", kind="week_pace", message="Slowed to 1 of 5 agents: week 38% used", window="week",
                numbers="week 38% used, 14% of the week passed", setting="billing.pace_week_slow")
    budget = FixedBudget(1)
    budget.gate = lambda *a, **k: gate
    e = _engine(cfg, slots=5, budget=budget, programmer=3)
    for n in "AB":
        e.board.create(n, status="planned", role="programmer")
    e.tick()
    limit = _snap(e)["now"]["limit"]
    assert limit["text"] == "1 of 5 agents: week usage ahead of pace. Full speed when it catches up."
    assert limit["text"] == ops.speed_info(speed.gate_info_of(gate, 5, 1), 1, 5)["text"]
    assert "week 38% used" in limit["detail"]
