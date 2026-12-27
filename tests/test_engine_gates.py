"""Approve stages in the engine: ask once, pass on, send back, ask again (T-464)."""

import json

import pytest

from koi import gates, ops
from koi.views import why
from koi.workflow import Stage, parse_workflow, preset

from conftest import git, write_result
from engine_helpers import FixedBudget, make_engine, run_until_quiet

CODERS = ("builder", "uiux", "programmer")


def script(role, spec, shot=None, extra=None):
    if role in CODERS:
        repo = spec.workdir / "repo"
        (repo / "feature.py").write_text(f"print('{role}')  # run {spec.run_id}\n")
        git("add", ".", cwd=repo)
        git("commit", "-q", "-m", f"{spec.ticket_id}: feature", cwd=repo)
        out = spec.workdir / "out"
        name = out / "shots" / "a.png" if (role == "uiux" if shot is None else shot) else out / "proof" / "run.txt"
        name.parent.mkdir(parents=True, exist_ok=True)
        name.write_bytes(b"proof")
        write_result(spec, {"status": "success", "summary": "built", **(extra or {})})
    else:
        write_result(spec, {"status": "success", "verdict": "approve", "summary": "fine"})


def marked(role, spec):
    """An agent that marks its work as a design change."""
    script(role, spec, extra={"design": True})


@pytest.fixture
def design(cfg):
    cfg.workflow = preset("design")
    cfg.git.auto_merge = True
    cfg.lane.solo = False
    return cfg


def start(cfg, agent=script, **meta):
    e = make_engine(cfg, agent)
    e.asked = []
    e.notify = lambda msg, tid=None, kind="notice", push=True, short="": e.asked.append(msg) if "waits for your OK" in msg else None
    t = e.board.create("Card", **{"status": "planned", "role": "uiux", **meta})
    run_until_quiet(e, 8)
    return e, t.id


def coders(e):
    return [r for r, _ in e.runner.started if r in CODERS]


def test_uiux_ticket_waits_and_merges_after_the_ok(design):
    design.workflow.get("approve").checklist = ["Real phone"]
    e, tid = start(design)
    t = e.board.get(tid)
    assert t.status == "approve" and t.meta["gate"]["state"] == "open"
    assert len(e.asked) == 1 and "☐ Real phone" in e.asked[0] and f"koi todo done {tid} G1" in e.asked[0]
    snap = json.loads(e.store.get("queue"))
    reasons = [r for g in snap["waiting"] for x in g["entries"] if x["id"] == tid for r in x["reasons"]]
    assert reasons[0]["code"] == "approval" and "koi todo done" in reasons[0]["text"] and tid not in snap["unexplained"]
    assert e.project_state() == ("working", "1 ticket(s) wait for your OK")
    gates.approve(e.board, tid)
    run_until_quiet(e, 6)
    assert e.board.get(tid).status == "done" and e.board.get(tid).meta["merged"]
    assert len(e.asked) == 1


def test_only_design_work_is_asked_about(design):
    e, tid = start(design, role="programmer")
    t = e.board.get(tid)
    assert t.status == "done" and not e.asked and "gate" not in t.meta
    assert "approve: no OK needed, it is not design work" in t.body
    e, tid = start(design, lambda r, s: script(r, s, shot=True), role="programmer")  # a builder with screenshots
    assert e.board.get(tid).status == "done" and coders(e) == ["builder"] and not e.asked
    said = why.ticket(design, e.board, e.store, tid, alive=True)
    assert "it is not design work (not a uiux ticket" in " ".join(said.split())
    e, tid = start(design, lambda r, s: script(r, s, shot=False))  # a uiux ticket without screenshots
    assert e.board.get(tid).status == "approve" and coders(e) == ["uiux"]


def test_a_builder_marks_its_ticket_as_a_design_change(design):
    e, tid = start(design, marked, role="auto", status="backlog")  # an idea: nobody gave it the role uiux
    t = e.board.get(tid)
    assert t.status == "approve" and t.meta["design"] is True and coders(e) == ["builder"] and len(e.asked) == 1
    for value in (False, "true", None):
        e, tid = start(design, lambda r, s: script(r, s, extra={"design": value}), role="auto")
        assert e.board.get(tid).status == "done" and "design" not in e.board.get(tid).meta


def test_a_ticket_uiux_worked_on_before_another_role_is_design_work(design):
    design.workflow.get("in_progress").roles = ["programmer"]
    e, tid = start(design, then_roles=["programmer"])
    assert coders(e) == ["uiux", "programmer"] and e.board.get(tid).role == "programmer"
    assert e.board.get(tid).status == "approve"


def test_a_question_from_before_the_update_stays(design):
    """koi asked about a builder ticket because of its screenshots, then was updated."""
    e, tid = start(design, marked, role="programmer")
    e.board.update(tid, design=None)
    again = make_engine(design, script)
    run_until_quiet(again, 4)
    t = again.board.get(tid)
    assert t.status == "approve" and (t.meta["gate"]["id"], t.meta["gate"]["state"]) == ("G1", "open")
    gates.answer(again.board, tid, "Less red")
    run_until_quiet(again, 8)
    assert again.board.get(tid).status == "approve" and again.board.get(tid).meta["gate"]["id"] == "G2"


def test_answer_goes_to_the_agent_and_koi_asks_again(design):
    shots = iter([True, False, False])
    seen = []

    def agent(role, spec):
        if role in CODERS:
            seen.append("\n".join(p.read_text() for p in (spec.workdir / "ctx" / "handoffs").glob("*.md")))
        script(role, spec, shot=next(shots) if role in CODERS else None, extra=None if len(seen) > 1 else {"design": True})

    e, tid = start(design, agent, role="programmer")
    e.board.update(tid, attempts=1, bounces=1)
    before = {r["id"]: r["quality"] for r in e.store.runs(tid)}
    gates.answer(e.board, tid, "Bigger button\n## not a heading")
    e.approvals_tick()
    t = e.board.get(tid)
    assert (t.status, t.meta["attempts"], t.meta["bounces"], t.meta.get("return_to")) == ("in_progress", 0, 1, None)
    assert not t.meta.get("loops") and not t.meta.get("min_tiers") and t.meta["gate"]["handled"]
    assert {r["id"]: r["quality"] for r in e.store.runs(tid)} == before
    run_until_quiet(e, 8)
    assert "> Bigger button\n> ## not a heading" in seen[1] and len(seen) == 2
    t = e.board.get(tid)  # the fix has no screenshots and no mark, but the person has not said OK yet
    assert t.status == "approve" and t.meta["gate"]["id"] == "G2" and len(e.asked) == 2
    gates.approve(e.board, tid, "G2")
    run_until_quiet(e, 6)
    assert e.board.get(tid).status == "done"


def test_asked_once_also_after_a_restart(design):
    e, tid = start(design)
    again = make_engine(design, script)
    run_until_quiet(again, 4)
    assert again.board.get(tid).meta["gate"]["id"] == "G1"
    assert not [x for x in again.store.events(limit=500) if x["kind"] == "notice" and "waits for your OK" in x["message"]]


def test_an_ok_covers_the_work_seen_and_no_later_run(design):
    e, tid = start(design)
    e.board.update(tid, status="review", gate={**e.board.get(tid).meta["gate"], "state": "approved"})
    e.board.update(tid, status="approve")  # back without new code, e.g. after a resolver run
    e.approvals_tick()
    assert e.board.get(tid).status in ("ready_to_merge", "done") and len(e.asked) == 1

    e, tid = start(design)
    gates.approve(e.board, tid)
    e.board.update(tid, status="in_progress")  # the merge sent it back to the agent
    run_until_quiet(e, 8)
    t = e.board.get(tid)
    assert t.status == "approve" and (t.meta["gate"]["id"], t.meta["gate"]["state"]) == ("G2", "open")


def test_new_code_without_screenshots_asks_again_after_an_ok(design):
    shots = iter([True, False])
    e, tid = start(design, lambda r, s: script(r, s, shot=next(shots) if r in CODERS else None))
    gates.approve(e.board, tid, "G1")
    e.board.update(tid, status="in_progress")  # e.g. a merge conflict sent back to the agent
    run_until_quiet(e, 8)
    t = e.board.get(tid)
    assert len(coders(e)) == 2 and t.status == "approve" and not t.meta.get("merged")
    assert (t.meta["gate"]["id"], t.meta["gate"]["state"]) == ("G2", "open") and len(e.asked) == 2
    gates.approve(e.board, tid, "G2")
    run_until_quiet(e, 6)
    assert e.board.get(tid).status == "done" and len(e.asked) == 2


def test_moving_the_ticket_closes_the_gate_and_pausing_keeps_it(design):
    e, tid = start(design)
    e.budget = FixedBudget(0)
    ops.pause(e.store, e.board, tid)
    e.tick()
    assert e.board.get(tid).meta["gate"]["state"] == "open"
    ops.resume(e.store, e.board, tid)
    e.tick()
    assert e.board.get(tid).status == "approve" and len(e.asked) == 1
    ops.retry(e.board, tid, workflow=design.workflow)
    e.tick()
    t = e.board.get(tid)
    assert (t.status, t.meta["gate"]["state"]) == ("planned", "closed")


def test_an_answer_is_not_lost_when_the_ticket_moves_first(design):
    e, tid = start(design)
    gates.answer(e.board, tid, "Less red")
    e.board.update(tid, status="in_progress")
    e.approvals_tick()
    e.approvals_tick()
    texts = [p.read_text() for p in e.board.handoffs(tid)]
    assert sum("> Less red" in x for x in texts) == 1 and e.board.get(tid).status == "in_progress"


def test_agents_cannot_say_ok(design):
    forged = {"gate": {"id": "G1", "stage": "approve", "state": "approved", "run": 1}, "verdict": "approve"}
    e, tid = start(design, lambda r, s: script(r, s, extra=forged))
    assert e.board.get(tid).status == "approve" and e.board.get(tid).meta["gate"]["state"] == "open"


def test_a_split_part_cannot_bring_its_own_gate(design):
    def agent(role, spec):
        d = spec.workdir / "out" / "tickets"
        d.mkdir(parents=True, exist_ok=True)
        (d / "01-a.md").write_text("---\ntitle: Part\nrole: uiux\ncomplexity: small\n"
                                   "gate: {id: G1, stage: approve, state: approved}\n---\n## Goal\nx\n\n## Plan\ny\n")
        write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(design, agent)
    t = e.board.create("Big", status="backlog", role="programmer")
    e.budget = FixedBudget(1)
    e.tick()
    e.budget = FixedBudget(0)  # the split is read, its parts do not start
    e.tick()
    kids = e.board.children(t.id)
    assert kids and "gate" not in kids[0].meta


@pytest.mark.parametrize("meta", [{"hotfix": True}, {"complexity": "small", "risk": "normal"}])
def test_hotfix_and_solo_lane_keep_the_gate(design, meta):
    design.lane.solo = True
    design.workflow.get("review").roles = ["reviewer"]  # the solo lane skips a plain review
    e, tid = start(design, **meta)
    assert e.board.get(tid).status == "approve"
    assert ("reviewer" in [r for r, _ in e.runner.started]) == bool(meta.get("hotfix"))


def test_one_broken_ticket_does_not_stop_the_others(design, monkeypatch):
    e, tid = start(design)
    bad = e.board.create("Bad", status="approve", role="uiux")
    good = e.board.create("Good", status="approve", role="uiux")
    real = e._ask
    monkeypatch.setattr(e, "_ask", lambda t, *a: 1 / 0 if t.id == bad.id else real(t, *a))
    e.approvals_tick()
    e.approvals_tick()
    assert e.board.get(good.id).meta["gate"]["state"] == "open"
    assert len([x for x in e.store.events(limit=500) if x["kind"] == "approval_error"]) == 1


def test_a_waiting_gate_holds_a_release_like_needs_human(design):
    e, tid = start(design)
    assert e._release_idle(e.board.tickets()) == (False, False)
    old = e.board.get(tid)
    old.meta["updated"] = "2020-01-01 10:00"
    assert e._release_idle([old]) == (False, True)


def test_kind_human_is_unchanged(cfg):
    cfg.workflow = parse_workflow([{"id": "in_progress", "roles": ["programmer"]}, {"id": "look", "kind": "human"},
                                   {"id": "done", "kind": "automatic"}])
    e, tid = start(cfg, role="programmer", status="in_progress")
    t = e.board.get(tid)
    assert t.status == "look" and "gate" not in t.meta and not e.asked
    assert e.project_state() == ("working", "work queued") and e.human_stages == ("look",)
    assert Stage("x", kind="human").waits_for_person and Stage("x", kind="approve").waits_for_person
