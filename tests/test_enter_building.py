"""A ticket enters Building when a role that writes code starts on it from Ideas (T-457)."""

import pytest

from koi import cli, ops
from koi.board import Ticket
from koi.cli import main
from koi.engine_parts.common import building_status, role_for, stage_of
from koi.plan_queue import plan_queue
from koi.telegram import TelegramBot
from koi.web import api_actions, api_board, common
from koi.workflow import parse_workflow, preset

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from test_engine_builder import builder_agent, default_flow
from test_person_stop import engine as working_engine
from workflows import old_roles


def ticket(status="backlog", **meta):
    return Ticket(None, {"id": "T-001", "status": status, **meta}, "")


def custom(*stages):
    return parse_workflow([*stages, {"id": "done", "kind": "automatic"}])


def start(cfg, script, **kw):
    e = make_engine(default_flow(cfg), script)
    t = e.board.create("Job", status="backlog", **kw)
    e.schedule()
    return e, t.id


def test_start_moves_to_building_and_views_agree(cfg):
    e, tid = start(cfg, builder_agent([]))
    t = e.board.get(tid)
    assert (t.status, t.meta["started_from"], t.origin) == ("in_progress", "backlog", "backlog")
    assert [r["role"] for r in e.store.active_runs()] == ["builder"]
    assert api_board.role_tag(t, None, cfg.workflow) == "builder"


def test_pass_goes_to_review_and_clears_the_marker(cfg):
    e, tid = start(cfg, builder_agent([], verdicts=["request_changes"]))
    e.check_runs()
    t = e.board.get(tid)
    assert t.status == "review" and "started_from" not in t.meta
    e.schedule()
    e.check_runs()  # rejected: rework is past Ideas, so it can no longer be split
    t = e.board.get(tid)
    assert (t.status, t.origin) == ("in_progress", "in_progress")


def test_split_goes_to_split(cfg):
    e, tid = start(cfg, builder_agent([], split="first"))
    e.check_runs()
    t = e.board.get(tid)
    assert t.status == "split" and "started_from" not in t.meta


def test_question_goes_to_needs_you_and_back_to_ideas(cfg):
    e, tid = start(cfg, lambda role, spec: write_result(
        spec, {"status": "needs_human", "human_only": True, "questions": ["pay?"]}))
    e.check_runs()
    t = e.board.get(tid)
    assert (t.status, t.meta["return_to"]) == ("needs_human", "backlog")
    assert "started_from" not in e.retry(tid).meta and e.board.get(tid).status == "backlog"


def test_failed_run_is_retried_by_the_builder_and_may_still_split(cfg):
    split, runs = builder_agent([], split="first"), []

    def script(role, spec):
        runs.append((role, (spec.workdir / "ctx" / "ticket.md").read_text()))
        if len(runs) == 1:
            write_result(spec, {"status": "failed", "summary": "broke"})
        else:
            split(role, spec)

    e, tid = start(cfg, script)
    e.check_runs()
    t = e.board.get(tid)
    assert (t.status, t.meta["attempts"], t.origin) == ("in_progress", 1, "backlog")
    other = e.board.create("Fresh idea", status="backlog")
    assert [c.id for c, _ in e.candidates()] == [tid, other.id]  # keeps its place
    e.board.update(other.id, status="paused")
    e.schedule()
    e.check_runs()
    assert [r for r, _ in runs] == ["builder", "builder"] and "started_from: backlog" in runs[1][1]
    assert e.board.get(tid).status == "split"


def test_too_many_failures_go_back_to_ideas(cfg):
    e, tid = start(cfg, lambda role, spec: write_result(spec, {"status": "failed", "summary": "broke"}))
    for _ in range(cfg.limits.max_attempts):
        e.check_runs()
        e.schedule() if e.board.get(tid).meta.get("replans", 0) == 0 else None
    t = e.board.get(tid)
    assert (t.status, t.meta["replans"]) == ("backlog", 1) and "started_from" not in t.meta


@pytest.mark.parametrize("how", ["down", "lost"])
def test_restart_runs_the_builder_again(cfg, how):
    e, tid = start(cfg, builder_agent([]))
    if how == "down":
        e.shutdown()
    else:
        run = e.store.active_runs()[0]
        e.finish_run(run, lost=True)
    t = e.board.get(tid)
    assert (t.status, t.origin, t.meta["attempts"]) == ("in_progress", "backlog", 0)
    e2 = make_engine(cfg, builder_agent([]))  # koi up again
    e2.schedule()
    assert [(r["ticket_id"], r["role"]) for r in e2.store.active_runs()] == [(tid, "builder")]
    e2.check_runs()
    assert e2.board.get(tid).status == "review"


def test_run_that_cannot_start_leaves_the_ticket_in_ideas(cfg):
    e = make_engine(default_flow(cfg), builder_agent([]))
    t = e.board.create("Job", status="backlog")

    def broken(spec):
        raise RuntimeError("no space")

    e.runner.start = broken
    e.schedule()
    assert e.board.get(t.id).status == "backlog"


def test_planner_stays_in_ideas(cfg):
    cfg.workflow = old_roles()
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job", status="backlog")
    e.schedule()
    assert [r["role"] for r in e.store.active_runs()] == ["planner"]
    assert e.board.get(t.id).status == "backlog" and "started_from" not in e.board.get(t.id).meta


def test_pause_and_resume_return_to_ideas(cfg):
    e, tid = start(cfg, lambda role, spec: write_result(spec, {"status": "failed", "summary": "broke"}))
    e.check_runs()
    ops.pause(e.store, e.board, tid)
    ops.resume(e.store, e.board, tid)
    assert e.board.get(tid).status == "backlog"


def start_working(cfg):
    """A builder started from Ideas that works until it is stopped or put in `runner.ended`."""
    e = working_engine(default_flow(cfg), builder_agent([]))
    t = e.board.create("Job", status="backlog")
    e.schedule()
    return e, t.id


def resume_ops(e, tid):
    ops.resume(e.store, e.board, tid, workflow=e.cfg.workflow)


def resume_telegram(e, tid):
    assert TelegramBot(e, [1], None).handle(f"/resume {tid}") == f"{tid} resumed"


def resume_dashboard(e, tid):
    assert api_actions.post_action(f"/api/projects/{e.cfg.name}/tickets/{tid}/resume", {})["ok"]


def resume_cli(e, tid):
    assert main(["-p", e.cfg.name, "resume", tid]) == 0


@pytest.mark.parametrize("resume", [resume_ops, resume_telegram, resume_dashboard, resume_cli])
def test_resume_while_the_builder_still_runs_stays_in_building(cfg, monkeypatch, resume):
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    monkeypatch.setattr(common, "load_project", lambda name: cfg)
    e, tid = start_working(cfg)
    ops.pause(e.store, e.board, tid)
    assert "started_from" not in e.board.get(tid).meta
    resume(e, tid)
    t = e.board.get(tid)
    assert (t.status, t.origin, t.meta["return_to"]) == ("in_progress", "backlog", None)
    e.stop_by_person()
    assert [r["role"] for r in e.store.active_runs()] == ["builder"] and not e.runner.stopped
    e.runner.ended.add(e.store.active_runs()[0]["handle"])
    e.check_runs()
    t = e.board.get(tid)
    assert t.status == "review" and "started_from" not in t.meta


def test_builder_that_went_on_after_a_resume_may_still_split(cfg):
    e, tid = start(cfg, builder_agent([], split="first"))
    ops.pause(e.store, e.board, tid)
    resume_ops(e, tid)
    e.check_runs()
    assert e.board.get(tid).status == "split"


def test_resume_after_the_run_was_stopped_goes_back_to_ideas(cfg):
    e, tid = start_working(cfg)
    ops.pause(e.store, e.board, tid)
    e.stop_by_person()
    assert len(e.runner.stopped) == 1 and not e.store.active_runs()
    resume_ops(e, tid)
    assert (e.board.get(tid).status, "started_from" in e.board.get(tid).meta) == ("backlog", False)
    e.schedule()
    assert (e.board.get(tid).status, e.board.get(tid).origin) == ("in_progress", "backlog")


def test_resume_looks_only_at_the_runs_of_this_ticket(cfg):
    e, tid = start(cfg, builder_agent([]))
    other = e.board.create("Other", status="backlog")
    ops.pause(e.store, e.board, other.id)
    resume_ops(e, other.id)
    assert e.store.active_runs() and e.board.get(other.id).status == "backlog"


def test_resume_while_the_planner_runs_stays_in_ideas(cfg):
    cfg.workflow = old_roles()
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job", status="backlog")
    e.schedule()
    ops.pause(e.store, e.board, t.id)
    resume_ops(e, t.id)
    assert [r["role"] for r in e.store.active_runs()] == ["planner"]
    assert e.board.get(t.id).status == "backlog" and "started_from" not in e.board.get(t.id).meta


@pytest.mark.parametrize("status", ["planned", "in_progress", "review"])
def test_resume_returns_to_a_stage_past_ideas(cfg, status):
    e = make_engine(default_flow(cfg), builder_agent([]))
    t = e.board.create("Job", status=status)
    ops.pause(e.store, e.board, t.id)
    resume_ops(e, t.id)
    assert e.board.get(t.id).status == status and "started_from" not in e.board.get(t.id).meta


def test_limits_do_not_count_a_ticket_in_building_as_planned_ahead(cfg):
    e, tid = start(cfg, builder_agent([]))
    idea = e.board.create("Next", status="backlog", priority=3)
    allowed, waiting = plan_queue(e.board.tickets(), {tid}, 1, cfg.workflow)
    assert [t.id for t in allowed] == [idea.id] and waiting == []
    for n in range(cfg.limits.max_merging + 1):
        e.board.create(f"Ready {n}", status="ready_to_merge")
    assert e.candidates() == []  # max_merging holds builds from Ideas as before


def test_custom_workflow_keeps_the_ideas_stage_rules(cfg):
    """Ideas builds, then uiux polishes in Building: the first run shows in Building, its pass still leads there."""
    cfg.workflow = custom({"id": "backlog", "roles": ["programmer"], "max_turns": 7},
                          {"id": "in_progress", "roles": ["reviewer"]})
    assert building_status(ticket(), "programmer", cfg.workflow) is None  # Building does not write code here
    cfg.workflow = custom({"id": "backlog", "roles": ["programmer"], "max_turns": 7, "on_pass": "in_progress"},
                          {"id": "in_progress", "roles": ["programmer"]})
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job", status="backlog")
    e.schedule()
    got = e.board.get(t.id)
    assert got.status == "in_progress" and stage_of(got, cfg.workflow).max_turns == 7
    e.check_runs()
    got = e.board.get(t.id)
    assert got.status == "in_progress" and got.origin == "in_progress"  # now the Building stage itself
    run_until_quiet(e)
    assert len(e.store.runs(t.id)) == 2


def test_rules_without_an_engine():
    wf, std = preset("default"), old_roles()
    assert building_status(ticket(), "builder", wf) == "in_progress"
    assert building_status(ticket(), "planner", std) is None
    assert building_status(ticket("planned"), "builder", wf) is None
    assert building_status(ticket(), "programmer", custom({"id": "backlog", "roles": ["programmer"]})) is None
    shown = ticket("in_progress", started_from="backlog")
    assert role_for(shown, wf) == "builder"
    assert role_for(shown, std) == "programmer"  # preset switched: Building's own role, not the planner
    assert ticket("review", started_from="backlog").origin == "review"  # status edited by hand
