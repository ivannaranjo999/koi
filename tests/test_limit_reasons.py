"""T-410: every wait names the limit that causes it, with its setting, and every surface names the same one."""

import json
import threading

from engine_helpers import FixedBudget, happy_agent, make_engine
from koi import limit_reasons, queue, speed, textfmt
from koi.budget import Gate
from koi.supervisor import Supervisor
from screens import status


def _engine(cfg, slots=5, budget=None):
    cfg.billing.max_parallel = slots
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
    return speed.speed_sentence(None, f["running"], f["max"], ready=f["ready"], held=f["held"])


def _file_limited(cfg):
    cfg.limits.max_same_file = 1
    e = _engine(cfg)
    for i in range(8):
        e.board.create(f"Build {i}", status="planned", role="builder", touches=[f"src/{i % 3}.py"])
    e.tick()
    assert len(e.store.active_runs()) == 3
    return e


SHORT = "3 of 5 agents: 5 tickets wait for files in use."


def test_status_names_the_limit(cfg):
    e = _file_limited(cfg)
    f = _facts(e)
    assert _sentence(e) == SHORT
    info = speed.speed_info(None, f["running"], f["max"], held=f["held"])
    assert info["cause"] == "same_file_cap" and info["detail"].startswith("Same-file cap: 5 tickets wait")
    assert info["settings"] == ["limits.max_same_file", "billing.max_parallel"]


def test_every_surface_names_the_same_limit(cfg, monkeypatch):
    monkeypatch.setattr(textfmt, "width", lambda: 200)  # the wording, not how the table wraps it
    e = _file_limited(cfg)
    snap = _snap(e)
    assert snap["now"]["limit"]["text"] == SHORT and snap["now"]["limit"]["detail"].startswith("Same-file cap: src/0.py")
    assert _group(snap, "same_files")["entries"]
    text = queue.render_text(snap)
    assert text.splitlines()[0] == "agents ###-- 3/5  waits: same files"
    assert "max_same_file" not in text and "when T-1 merges" in text  # setting: `koi describe`


def test_the_total_of_all_projects_is_named_with_its_setting(cfg):
    e = _engine(cfg)
    e._solo_supervisor().gcfg.max_agents_total = 3
    for i in range(4):
        e.board.create(f"Build {i}", status="planned", role="builder")
    e.tick()
    g = _group(_snap(e), "agents_total")
    assert g["summary"] == "Agent limit of all projects: 3/3 (max_agents_total)"


def test_no_slot_names_the_agent_total(cfg):
    e = _engine(cfg, slots=1)
    for n in "AB":
        e.board.create(n, status="planned", role="builder")
    e.tick()
    g = _group(_snap(e), "no_slot")
    assert g["summary"] == "Agent limit: 1/1 (billing.max_parallel)"
    assert _snap(e)["now"]["limit"]["text"] == "1 of 1 agents: all slots are busy."
    assert "all 1 agent slots are busy (billing.max_parallel)" in g["entries"][0]["reasons"][0]["text"]


def test_usage_slowdown_is_not_called_a_busy_slot(cfg):
    e = _engine(cfg, slots=5, budget=FixedBudget(1))
    a, b = (e.board.create(n, status="planned", role="builder") for n in "AB")
    e.tick()
    snap = _snap(e)
    assert len(e.store.active_runs()) == 1 and _code_of(snap, b.id) == "usage_slow"


def test_failed_start_is_not_called_a_busy_slot(cfg, monkeypatch):
    e = _engine(cfg)
    a = e.board.create("A", status="planned", role="builder")
    monkeypatch.setattr(e, "try_start", lambda *x, **k: False)
    e.tick()
    snap = _snap(e)
    assert _code_of(snap, a.id) == "start_retry"
    assert snap["now"]["limit"] is None  # a retry is no limit
    line = _sentence(e)
    assert line == "0 of 5 agents: 1 ready ticket waits. See koi get tickets."
    assert "start_retry" not in [h["code"] for h in _facts(e)["held"]]


def test_the_merging_limit_names_no_setting():
    assert limit_reasons.reason("wip_full", 3, 2)["text"].endswith("limit 2")  # no setting changes it
    new = {"code": "wip_full", "project": "a", "role": "", "used": 3, "limit": 2, "setting": "", "text": "", "count": 1}
    old = {**new, "project": "b", "setting": "limits.max_merging"}  # a snapshot saved before the setting went
    assert limit_reasons.summary([new])["text"] == "Merging limit: a 3/2" and limit_reasons.summary([new])["settings"] == []
    assert limit_reasons.summary([new, old])["text"] == "Merging limit: a 3/2, b 3/2"


GATE = {"kind": "week_pace", "allowed": 3, "max": 5, "message": "Slowed", "numbers": "week 38% used", "cause": "week_pace"}
HELD = [{"code": "agents_total", "project": "", "used": 1, "limit": 1,
         "setting": "max_agents_total", "text": "", "count": 4}]


def test_gate_leads_only_when_its_agents_are_used_up():
    assert speed.speed_info(GATE, running=3, mx=5, held=HELD)["cause"] == "week_pace"
    info = speed.speed_info(GATE, running=1, mx=5, held=HELD)
    assert info["cause"] == "agents_total" and "max_agents_total" in info["detail"]
    assert speed.speed_info(None, running=5, mx=5, held=HELD)["cause"] == "full"
    assert speed.speed_info(None, running=1, mx=5, held=HELD, paused=True)["cause"] == "paused"


def test_main_limit_and_the_others():
    same = {"code": "same_files", "used": None, "limit": None, "setting": "limits.max_same_file",
            "text": "x", "count": 9}
    assert speed.speed_info(None, 1, 5, held=HELD + [same])["cause"] == "same_file_cap"
    assert limit_reasons.summary([]) is None and limit_reasons.summary(None) is None  # old state.json


def test_projects_are_named_when_koi_runs_several(cfg):
    e = _engine(cfg, slots=1)
    for n in "AB":
        e.board.create(n, status="planned", role="builder")
    e.tick()
    facts = limit_reasons.held(e.reasons.all(), "alpha")
    assert limit_reasons.summary(facts)["text"].startswith("Agent limit: alpha 1/1")
    assert Supervisor.solo(e).speed_facts()["held"][0]["project"] == ""


def test_waiting_for_an_mcp_server_is_named(cfg, monkeypatch):
    e = _engine(cfg)
    a = e.board.create("A", status="planned", role="builder")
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
    e = _engine(cfg, slots=5, budget=budget)
    for n in "AB":
        e.board.create(n, status="planned", role="builder")
    e.tick()
    limit = _snap(e)["now"]["limit"]
    assert limit["text"] == "1 of 5 agents: week usage ahead of pace. Full speed when it catches up."
    assert limit["text"] == speed.speed_info(speed.gate_info_of(gate, 5, 1), 1, 5)["text"]
    assert "week 38% used" in limit["detail"]
