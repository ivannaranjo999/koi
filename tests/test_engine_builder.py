"""The lean preset: one builder session, a diff-only review, merge (T-412)."""

from koi.config import _build_workflow
from koi.prompts import user_prompt
from koi.workflow import default_workflow, parse_workflow, preset

from conftest import git, write_result
from engine_helpers import make_engine, run_until_quiet


def builder_agent(seen, split=None, verdicts=None, extra=None):
    def script(role, spec):
        seen.append((role, spec.model, (spec.workdir / "ctx" / "system.md").read_text()))
        if role == "reviewer":
            assert "feature.py" in (spec.workdir / "ctx" / "diff.patch").read_text()
            verdict = verdicts.pop(0) if verdicts else "approve"
            write_result(spec, {"status": "success", "verdict": verdict, "summary": "reviewed"})
            return
        assert role in ("builder", "uiux"), role
        first = not any(r == role for r, *_ in seen[:-1])
        if split and role == "builder" and first:
            (spec.workdir / "out" / "tickets").mkdir(parents=True, exist_ok=True)
            for n, r in (("01", "programmer"), ("02", "uiux")):
                (spec.workdir / "out" / "tickets" / f"{n}-part.md").write_text(
                    f"---\ntitle: Part {n}\nrole: {r}\nsplit_reason: two modules\n---\n## Goal\nx\n")
            write_result(spec, {"status": "success", "summary": "split"}, "# split\n")
            return
        repo = spec.workdir / "repo"
        (repo / "feature.py").write_text(f"print({spec.run_id})\n")
        git("add", ".", cwd=repo)
        git("commit", "-q", "-m", f"{spec.ticket_id}: feature", cwd=repo)
        (spec.workdir / "out" / "proof").mkdir(parents=True, exist_ok=True)
        (spec.workdir / "out" / "proof" / "run.txt").write_text("$ python feature.py\n1\n")
        write_result(spec, {"status": "success", "summary": "built", **(extra or {})}, "# built\n")
    return script


def lean(cfg):
    cfg.workflow = preset("lean")
    return cfg


def merged(e, tid):
    """The usual last step: a ready_to_merge ticket merges the same way as under standard."""
    t = e.board.get(tid)
    assert t.status == "ready_to_merge", t.body
    assert e.merge(t)
    return e.board.get(tid).status == "done"


def test_preset_names_and_standard_unchanged():
    assert preset("lean").name == "lean" and default_workflow().name == "standard"
    assert parse_workflow([{"id": "done"}]).name == "custom"
    assert preset("standard").get("backlog").roles == ["planner"]


def test_lean_loads_from_config():
    assert _build_workflow("lean").ids == default_workflow().ids


def test_idea_is_built_reviewed_and_merged(cfg):
    seen = []
    e = make_engine(lean(cfg), builder_agent(seen))
    t = e.board.create("Small job", status="backlog")
    run_until_quiet(e)
    assert [s[0] for s in seen] == ["builder", "reviewer"]
    assert "# Role: builder" in seen[0][2]
    assert "# Add-on: diff review" in seen[1][2] and seen[1][1] == cfg.models.model("small")
    assert merged(e, t.id)


def test_small_normal_ticket_is_still_reviewed(cfg):
    seen = []
    cfg.lane.solo, cfg.lane.solo_review = True, "never"
    e = make_engine(lean(cfg), builder_agent(seen, extra={"complexity": "small", "risk": "normal"}))
    e.board.create("Tiny", status="backlog")
    run_until_quiet(e)
    assert [s[0] for s in seen] == ["builder", "reviewer"]


def test_builder_metadata_is_stored_and_bug_is_kept(cfg):
    extra = {"kind": "chore", "complexity": "large", "risk": "sensitive", "touches": ["feature.py"]}
    e = make_engine(lean(cfg), builder_agent([], extra=extra))
    t = e.board.create("Broken", status="backlog", kind="bug")
    run_until_quiet(e)
    got = e.board.get(t.id)
    assert got.kind == "bug" and got.meta["risk"] == "sensitive" and got.meta["complexity"] == "medium"
    assert got.touches == ["feature.py"]


def test_split_children_are_built_by_builder_or_uiux(cfg):
    seen = []
    e = make_engine(lean(cfg), builder_agent(seen, split="first"))
    t = e.board.create("Big job", status="backlog")
    run_until_quiet(e, 40)
    children = [c for c in e.board.tickets() if c.meta.get("parent") == t.id]
    assert len(children) == 2 and e.board.get(t.id).status == "split"
    assert sorted(s[0] for s in seen) == ["builder", "builder", "reviewer", "reviewer", "uiux"]
    assert [c.status for c in children] == ["ready_to_merge"] * 2


def test_rejection_goes_back_to_builder_and_late_tickets_are_ignored(cfg):
    seen = []
    e = make_engine(lean(cfg), builder_agent(seen, verdicts=["request_changes"]))
    t = e.board.create("Job", status="backlog")
    inner = e.runner.script

    def script(role, spec):
        if role == "builder" and seen:
            (spec.workdir / "out" / "tickets").mkdir(parents=True, exist_ok=True)
            (spec.workdir / "out" / "tickets" / "01-x.md").write_text("---\ntitle: X\n---\n")
        inner(role, spec)

    e.runner.script = script
    run_until_quiet(e)
    assert [s[0] for s in seen] == ["builder", "reviewer", "builder", "reviewer"]
    assert len(e.board.tickets()) == 1
    assert e.board.get(t.id).meta["bounces"] == 1
    assert merged(e, t.id)


def test_plan_ahead_does_not_hold_builder(cfg):
    cfg.limits.plan_ahead = 1
    e = make_engine(lean(cfg), builder_agent([]))
    for n in range(3):
        e.board.create(f"Idea {n}", status="backlog", priority=3)
    e.tick()
    assert [r["role"] for r in e.store.active_runs()] == ["builder", "builder"]  # max_parallel, not plan_ahead


def test_ticket_in_testing_still_finishes(cfg):
    seen = []
    e = make_engine(lean(cfg), lambda role, spec: (seen.append(role), write_result(
        spec, {"status": "success", "verdict": "pass", "summary": "ok"})))
    t = e.board.create("Old", status="testing")
    run_until_quiet(e)
    assert seen == ["tester"] and e.board.get(t.id).status == "ready_to_merge"


def test_planner_handoff_means_no_split(cfg):
    seen = []
    e = make_engine(lean(cfg), builder_agent(seen, split="first"))
    t = e.board.create("Already planned", status="backlog")
    e.board.add_handoff(t.id, "planner", "# plan\n")
    run_until_quiet(e, 3)
    assert len(e.board.tickets()) == 1


def test_builder_closes_a_non_bug(cfg):
    e = make_engine(lean(cfg), lambda role, spec: write_result(
        spec, {"status": "success", "resolution": "not_a_bug", "summary": "works as designed"}))
    t = e.board.create("Odd", status="backlog", kind="bug")
    run_until_quiet(e)
    got = e.board.get(t.id)
    assert got.status == "done" and got.meta["resolution"] == "not_a_bug"


def test_stuck_ticket_goes_back_to_the_builder(cfg):
    e = make_engine(lean(cfg), builder_agent([]))
    t = e.board.create("Stuck", status="in_progress")
    e._replan(t, "stuck")
    got = e.board.get(t.id)
    assert got.status == "backlog" and "back to the builder" in got.body
    text = e.board.handoffs(t.id)[-1].read_text()
    assert "back with the builder" in text and "planner" not in text
    assert e._failures(got, "builder") == 1


def test_prompt_names_the_absolute_tickets_path():
    """The agent works in repo/, so a relative out/tickets would be written where koi never reads."""
    def prompt(role):
        return user_prompt(role, "T-1", "/work", [], False, "b", False, max_turns=60)

    assert "- /work/out/tickets/*.md" in prompt("builder") and "- /work/out/project-summary.md" in prompt("builder")
    assert "/work/out/tickets" not in prompt("programmer")


def test_run_prompt_names_the_folder_koi_reads_and_summary_is_kept(cfg):
    prompts = []
    inner = builder_agent([])

    def script(role, spec):
        if role == "builder":
            prompts.append((spec.workdir / "ctx" / "prompt.md").read_text())
            (spec.workdir / "out" / "project-summary.md").write_text("# Summary\n")
        inner(role, spec)

    e = make_engine(lean(cfg), script)
    e.board.create("Job", status="backlog")
    run_until_quiet(e)
    assert "/out/tickets/*.md" in prompts[0]
    assert e.board.summary_path.read_text() == "# Summary\n"


def test_builder_with_questions_is_judged_and_replanned(cfg):
    e = make_engine(lean(cfg), lambda role, spec: write_result(
        spec, {"status": "needs_human", "questions": ["which one?"]}))
    t = e.board.create("Vague", status="backlog")
    e.tick()
    e.tick()
    assert e.board.get(t.id).meta["replans"] >= 1
    assert e.store.db.execute("SELECT quality FROM runs WHERE role='builder' ORDER BY id").fetchone()[0] == 0
