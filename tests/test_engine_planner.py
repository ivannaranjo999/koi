"""Planner outcomes, splits, tiers, risk, kind, build roles."""

import pytest


from conftest import git, write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from workflows import old_roles


def test_planner_split_creates_dependent_tickets(cfg):
    def splitter(role, spec):
        if role == "builder":
            d = spec.workdir / "out" / "tickets"
            (d / "01-model.md").write_text("---\ntitle: Data model\nrole: programmer\npriority: 1\n---\n## Plan\nx\n")
            (d / "02-ui.md").write_text("---\ntitle: Screen\nrole: uiux\ndepends_on: [01]\n---\n## Plan\ny\n")
            write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(cfg, splitter)
    goal = e.board.create("Big goal")
    e.tick()  # start planner
    e.tick()  # collect result
    assert e.board.get(goal.id).status == "split"
    assert e.board.split_summary(e.board.get(goal.id)) == "split into T-2, T-3, 0 of 2 done"
    a, b = e.board.get("T-2"), e.board.get("T-3")
    assert a.status in ("planned", "in_progress") and (a.role, b.role) == ("programmer", "uiux")
    assert b.status == "planned"  # waits for T-2
    assert b.depends_on == ["T-2"]
    assert b.meta["parent"] == goal.id


def test_build_roles_run_in_sequence_before_review(cfg):
    cfg.workflow = old_roles()
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "build_roles": ["programmer", "uiux", "bogus", "uiux"],
                                "summary": "plan"}, "plan\n")
        elif role == "uiux":
            assert "02-programmer.md" in [p.name for p in (spec.workdir / "ctx" / "handoffs").glob("*.md")]
            repo = spec.workdir / "repo"
            (repo / "ui.css").write_text("a{}\n")
            git("add", ".", cwd=repo)
            git("commit", "-q", "-m", f"{spec.ticket_id}: ui", cwd=repo)
            write_result(spec, {"status": "success", "summary": "ui"}, "# ui\n")
        else:
            happy_agent(role, spec)
    e = make_engine(cfg, agent)
    t = e.board.create("Mixed")
    e.tick(); e.tick()
    t = e.board.get(t.id)
    assert (t.role, t.meta["then_roles"]) == ("programmer", ["uiux"])
    run_until_quiet(e)
    assert [r for r, _ in e.runner.started] == ["planner", "programmer", "uiux", "reviewer", "tester"]
    assert e.board.get(t.id).status == "ready_to_merge"


def test_no_build_roles_is_unchanged_and_import_honours_then(cfg):
    cfg.workflow = old_roles()
    def agent(role, spec):
        if role == "planner" and spec.ticket_id == "T-1":
            out = spec.workdir / "out"
            (out / "tickets").mkdir(parents=True, exist_ok=True)
            (out / "tickets" / "01-x.md").write_text("---\ntitle: X\nthen: [uiux, nope]\n---\n## Goal\n")
            write_result(spec, {"status": "success", "summary": "split"}, "split\n")
        else:
            happy_agent(role, spec)
    e = make_engine(cfg, agent)
    e.board.create("Big")
    e.tick(); e.tick()
    assert e.board.get("T-2").meta["then_roles"] == ["uiux"]
    e.board.create("Plain")
    e.tick(); e.tick()
    t = e.board.get("T-3")
    assert t.role == "programmer" and not t.meta.get("then_roles")


def test_bounce_log_names_actual_role(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("X", status="review", role="uiux")
    e.board.update(t.id, branch="b")
    e._bounce(e.board.get(t.id), "reviewer requested changes")
    assert "back to the uiux" in e.board.get(t.id).body


def test_sensitive_risk_floors_every_role_at_medium(cfg):
    e = make_engine(cfg, lambda r, s: None)
    t = e.board.create("Runner", complexity="small", risk="sensitive")
    n = e.board.create("Docs", complexity="small")
    for role in ("planner", "programmer", "reviewer", "tester"):
        assert e.model_for(t, role) == cfg.models.medium
    assert e.model_for(n, "programmer") == cfg.models.small
    cfg.models.routing["reviewer"] = {"small": "small", "medium": "small", "large": "small"}
    assert e.model_for(t, "reviewer") == cfg.models.medium
    fixed = e.board.create("Pinned", complexity="small", risk="sensitive", model="claude-x")
    assert e.model_for(fixed, "reviewer") == "claude-x"


def test_replan_keeps_escalated_tier(cfg):
    e = make_engine(cfg, lambda r, s: None)
    t = e.board.create("Big", complexity="small")
    e.board.update(t.id, attempts=4, role="programmer")
    t = e.board.get(t.id)
    assert e.model_for(t, "programmer") == cfg.models.large
    e._replan(t, "stuck")
    t = e.board.get(t.id)
    assert t.meta["min_tiers"] == {"programmer": "large"} and t.meta["attempts"] == 0
    e._after_planner(t, {"status": "success", "complexity": "small"}, cfg.runs_dir)
    t = e.board.get(t.id)
    assert t.meta["complexity"] == "small"
    assert e.model_for(t, "programmer") == cfg.models.large
    assert e.model_for(t, "reviewer") == cfg.models.small  # only the failing role keeps its floor (T-290)


def test_risk_from_planner_result_is_sticky_and_validated(cfg):
    e = make_engine(cfg, lambda r, s: None)
    t = e.board.create("X")
    e._after_planner(e.board.get(t.id), {"status": "success", "risk": "sensitive"}, cfg.runs_dir)
    assert e.board.get(t.id).meta["risk"] == "sensitive"
    e._after_planner(e.board.get(t.id), {"status": "success", "risk": "bogus"}, cfg.runs_dir)
    assert e.board.get(t.id).meta["risk"] == "sensitive"
    e._after_planner(e.board.get(t.id), {"status": "success", "risk": "normal"}, cfg.runs_dir)
    assert e.board.get(t.id).meta["risk"] == "normal"


def test_split_children_inherit_or_set_risk(cfg, tmp_path):
    e = make_engine(cfg, lambda r, s: None)
    parent = e.board.create("P", risk="sensitive")
    d = tmp_path / "tk"; d.mkdir()
    (d / "01-a.md").write_text("---\ntitle: A\n---\nbody\n")
    (d / "02-b.md").write_text("---\ntitle: B\nrisk: normal\n---\nbody\n")
    ids = e._import_tickets(e.board.get(parent.id), sorted(d.glob("*.md")))
    assert e.board.get(ids[0]).meta["risk"] == "sensitive"
    assert e.board.get(ids[1]).meta["risk"] == "normal"


def test_split_children_inherit_parent_priority_by_default(cfg, tmp_path):
    e = make_engine(cfg, lambda r, s: None)
    parent = e.board.create("P", priority=3)
    d = tmp_path / "tk"; d.mkdir()
    (d / "01-a.md").write_text("---\ntitle: A\npriority: 1\n---\nbody\n")  # planner value without a reason: ignored
    (d / "02-b.md").write_text("---\ntitle: B\n---\nbody\n")
    ids = e._import_tickets(e.board.get(parent.id), sorted(d.glob("*.md")))
    assert [e.board.get(i).priority for i in ids] == [3, 3]
    assert "priority" not in e.board.get(ids[0]).body


def test_split_child_keeps_planner_priority_with_reason_and_logs_it(cfg, tmp_path):
    e = make_engine(cfg, lambda r, s: None)
    parent = e.board.create("P", priority=3)
    d = tmp_path / "tk"; d.mkdir()
    (d / "01-a.md").write_text("---\ntitle: A\npriority: 1\npriority_reason: other parts need it\n---\nbody\n")
    (d / "02-b.md").write_text("---\ntitle: B\npriority: 5\npriority_reason: \"  \"\n---\nbody\n")  # blank reason
    (d / "03-c.md").write_text("---\ntitle: C\npriority: 9\npriority_reason: nonsense\n---\nbody\n")  # out of range
    ids = e._import_tickets(e.board.get(parent.id), sorted(d.glob("*.md")))
    a, b, c = (e.board.get(i) for i in ids)
    assert a.priority == 1
    assert "planner: priority 1 (parent P3): other parts need it" in a.body
    assert b.priority == 3 and "planner:" not in b.body
    assert c.priority == 3


def test_split_child_priority_helper_edge_cases():
    from koi.engine import _child_priority
    from pathlib import Path
    from koi.board import Ticket
    parent = Ticket(path=Path("T-1.md"), meta={"id": "T-1", "priority": 2}, body="")
    assert _child_priority({}, parent) == (2, None)
    assert _child_priority({"priority": "4", "priority_reason": "x"}, parent)[0] == 4
    assert _child_priority({"priority": "junk", "priority_reason": "x"}, parent) == (2, None)
    assert _child_priority({"priority": 0, "priority_reason": "x"}, parent) == (2, None)
    assert _child_priority({"priority": 5, "priority_reason": "  x  "}, parent)[0] == 5


def _planner_kind(kind_out):
    def agent(role, spec):
        if role == "planner":
            result = {"status": "success", "summary": "plan"}
            if kind_out is not None:
                result["kind"] = kind_out
            write_result(spec, result, "plan\n")
    return agent


@pytest.mark.parametrize("human, planned, expected", [
    ("feature", "bug", "bug"),        # the planner classifies a plain idea as a bug
    ("bug", "feature", "bug"),        # a human's bug is never downgraded
    ("feature", "chore", "chore"),
    ("feature", "epic", "feature"),   # unknown values are ignored
    ("feature", None, "feature"),     # no kind in the result: the ticket keeps its kind
])
def test_planner_kind_is_stored_unless_human_marked_bug(cfg, human, planned, expected):
    cfg.workflow = old_roles()
    e = make_engine(cfg, _planner_kind(planned))
    e.board.create("Thing", kind=human)
    e.tick(); e.tick()  # planner runs and its result is collected
    assert e.board.get("T-1").kind == expected
    assert e.board.get("T-1").status != "backlog"


def test_split_parts_take_their_own_kind_or_the_parents(cfg):
    def splitter(role, spec):
        if role == "builder":
            d = spec.workdir / "out" / "tickets"
            d.mkdir(parents=True, exist_ok=True)
            (d / "01-fix.md").write_text("---\ntitle: Fix\nkind: bug\n---\n## Goal\nx\n")
            (d / "02-tidy.md").write_text("---\ntitle: Tidy\nkind: nonsense\n---\n## Goal\ny\n")
            write_result(spec, {"status": "success", "summary": "split", "kind": "bug"})

    e = make_engine(cfg, splitter)
    e.board.create("Chore goal", kind="chore")
    e.tick(); e.tick()
    assert e.board.get("T-2").kind == "bug"
    assert e.board.get("T-3").kind == "chore"  # unknown part kind: inherits the parent's
    assert e.board.get("T-1").kind == "chore"  # a split parent keeps its kind (the planner's kind is for one ticket)


def test_split_parent_becomes_done_when_all_children_are(cfg):
    e = make_engine(cfg, lambda role, spec: None)
    parent = e.board.create("Big", status="split")
    a = e.board.create("A", status="done", parent=parent.id)
    b = e.board.create("B", status="needs_human", parent=parent.id)
    e.schedule()
    assert e.board.get(parent.id).status == "split"  # a child in needs_human keeps it open
    assert e.project_state()[0] != "idle"
    e.board.update(b.id, status="done")
    e.schedule()
    assert e.board.get(parent.id).status == "done"
    n = e.board.get(parent.id).text().count("is done")
    e.schedule()
    assert e.board.get(parent.id).text().count("is done") == n  # once


def test_old_done_split_parent_untouched_and_split_never_scheduled(cfg):
    e = make_engine(cfg, lambda role, spec: None)
    old = e.board.create("Old parent", status="done")
    e.board.create("Kid", status="done", parent=old.id)
    sp = e.board.create("Split", status="split")
    e.board.create("Kid2", status="needs_human", parent=sp.id)
    e.schedule()
    assert e.board.get(old.id).status == "done"
    assert [t for _, t in e.runner.started if t == sp.id] == []
