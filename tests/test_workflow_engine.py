"""The engine runs tickets through cfg.workflow (T-090)."""

import pytest

from koi.engine import active_statuses, role_for
from koi.engine_parts.common import (
    ACTIVE_STATUSES, HOLDING_STATUSES, INTEGRATE_STATUSES, holding_statuses, integrate_statuses,
)
from koi.workflow import Stage, Workflow, default_workflow, parse_workflow, validate

from conftest import git, write_result
from test_engine import happy_agent, make_engine, run_until_quiet
from workflows import planner_roles


def test_status_tuples_come_from_the_default_workflow():
    wf = default_workflow()
    assert active_statuses(wf) == ("backlog", "planned", "in_progress", "review")
    assert holding_statuses(wf) == ("backlog", "in_progress", "review")  # the builder writes code in Ideas
    assert integrate_statuses(wf) == ("backlog", "in_progress", "review", "ready_to_merge", "needs_human", "paused")
    assert (ACTIVE_STATUSES, HOLDING_STATUSES, INTEGRATE_STATUSES) == (
        active_statuses(wf), holding_statuses(wf), integrate_statuses(wf))


def _agents(*roles):
    stages = [{"id": f"s{n}", **({"roles": [r]} if r != "command" else {"tool": "command", "command": "true"})}
              for n, r in enumerate(roles)]
    wf = parse_workflow([*stages, {"id": "done", "kind": "automatic"}])
    assert validate(wf) == []
    return wf


def test_agent_stages_before_the_first_that_writes_code_hold_no_branch():
    assert holding_statuses(planner_roles()) == ("in_progress", "review")
    for planner in ("planner", "my-planner", "command"):  # the rule looks at the stages, never at a name
        assert holding_statuses(_agents(planner, "builder", "reviewer")) == ("s1", "s2")
    assert holding_statuses(_agents("planner", "auditor", "uiux", "planner")) == ("s2", "s3")
    assert holding_statuses(_agents("writer", "reviewer")) == ("s0", "s1")  # no stage writes code: all of them


def test_role_for_follows_the_stage(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("x", status="backlog")
    assert role_for(t) == "builder" and role_for(t, planner_roles()) == "planner"
    cfg.workflow = parse_workflow([{"id": "backlog", "roles": ["planner"]}, {"id": "audit", "roles": ["auditor"]},
                                   {"id": "done", "kind": "automatic"}])
    t.meta["status"] = "audit"
    assert role_for(t, cfg.workflow) == "auditor"
    assert active_statuses(cfg.workflow) == ("backlog", "audit")


def test_a_builder_ticket_in_ready_uses_the_settings_of_ready(cfg):
    """T-552: the usage gate and the model asked the Ideas stage, while the run started with the tool of Ready."""
    cfg.workflow.get("planned").tool = "codex"
    e = make_engine(cfg, happy_agent)
    ready = e.board.create("x", status="planned", role="programmer")
    assert e.role_for(ready) == "builder" and e._stage(ready, "builder").tool == "codex"
    moved = e.board.create("y", status="review", role="programmer")  # by hand, while its builder still ran
    assert e._stage(moved, "builder").on_pass == "review"  # its result is still reviewed
    assert e._stage(moved, "uiux").on_pass == "review"


def _custom_roles(cfg, *names):
    cfg.roles_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        (cfg.roles_dir / f"{n}.md").write_text(f"# {n}\nDo the {n} job.\n")


def _three_stage():
    wf = parse_workflow([
        {"id": "plan", "roles": ["planner"]},
        {"id": "build", "roles": ["builder"]},
        {"id": "done", "kind": "automatic"},
    ])
    assert validate(wf) == []
    return wf


def test_custom_three_stage_workflow_runs_to_the_end(cfg):
    cfg.workflow = _three_stage()
    _custom_roles(cfg, "planner")
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature", status="plan")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert [r for r, _ in e.runner.started] == ["planner", "builder"]  # no reviewer, no tester
    assert t.status in ("done", "ready_to_merge")
    assert t.meta["branch"]


def _writer_workflow(max_loops):
    wf = parse_workflow([
        {"id": "draft", "roles": ["writer"], "model": "small", "max_turns": 7},
        {"id": "check", "roles": ["checker"], "on_fail": "draft", "max_loops": max_loops},
        {"id": "done", "kind": "automatic"},
    ])
    assert validate(wf) == []
    return wf


def test_custom_roles_run_and_stage_settings_apply(cfg):
    cfg.workflow = _writer_workflow(2)
    _custom_roles(cfg, "writer", "checker")
    seen = []

    def script(role, spec):
        seen.append((role, spec.max_turns, spec.model))
        write_result(spec, {"status": "success", "verdict": "pass"})

    e = make_engine(cfg, script)
    t = e.board.create("Write docs", status="draft")
    run_until_quiet(e, 6)
    t = e.board.get(t.id)
    assert t.status == "done" and "nothing to merge" in t.body  # koi saves no branch of an own role: it cannot wait for a merge
    assert [r for r, *_ in seen] == ["writer", "checker"]
    assert seen[0][0] == "writer" and seen[0][1] == 7 and seen[0][2] == cfg.models.model("small")


@pytest.mark.parametrize("auto_merge", [True, False])
def test_a_built_ticket_whose_branch_was_deleted_is_not_done(cfg, auto_merge):
    cfg.git.auto_merge = auto_merge

    def script(role, spec):
        happy_agent(role, spec)
        if role == "reviewer":  # somebody deletes the branch while the review runs
            git("update-ref", "-d", f"refs/heads/{e.board.get(spec.ticket_id).meta['branch']}", cwd=cfg.repo)

    e = make_engine(cfg, script)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    e.sync_remote(force=True)
    t = e.board.get(t.id)
    assert t.status == "needs_human" and "its branch is missing" in t.text()


def test_loop_limit_gives_needs_human(cfg):
    cfg.workflow = _writer_workflow(2)
    _custom_roles(cfg, "writer", "checker")

    def script(role, spec):
        write_result(spec, {"status": "success", "verdict": "pass" if role == "writer" else "reject"})

    e = make_engine(cfg, script)
    t = e.board.create("Write docs", status="draft")
    run_until_quiet(e, 20)
    t = e.board.get(t.id)
    assert t.status == "needs_human"
    assert [r for r, _ in e.runner.started].count("checker") == 3  # 2 allowed loops, the third rejection stops
    assert "looped 2x" in t.body


def test_human_stage_waits_for_the_user(cfg):
    _custom_roles(cfg, "writer")
    cfg.workflow = parse_workflow([
        {"id": "draft", "roles": ["writer"]},
        {"id": "signoff", "kind": "human"},
        {"id": "done", "kind": "automatic"},
    ])
    e = make_engine(cfg, lambda role, spec: write_result(spec, {"status": "success"}))
    t = e.board.create("Write docs", status="draft")
    run_until_quiet(e, 6)
    assert e.board.get(t.id).status == "signoff"
    assert [r for r, _ in e.runner.started] == ["writer"]


def test_multi_role_stage_gets_the_combined_prompt(cfg):
    cfg.workflow = parse_workflow([
        {"id": "review", "roles": ["reviewer", "diffreview"]},
        {"id": "done", "kind": "automatic"},
    ])
    prompts = []

    def script(role, spec):
        prompts.append((spec.workdir / "ctx" / "system.md").read_text())
        write_result(spec, {"status": "success", "verdict": "approve"})

    e = make_engine(cfg, script)
    e.board.create("x", status="review")
    run_until_quiet(e, 3)
    assert "reviewer" in prompts[0].lower() and "add-on: diff review" in prompts[0].lower()
