"""Brain notes through the engine."""

import shutil


from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from workflows import old_roles


# ------------------------------------------------------------------ project brain
BRIEF = "---\nupdated: 2026-12-08\n---\n# Brief\nA test project. See [[Map]].\n"


def test_brain_notes_are_staged_and_applied_only_after_merge(cfg):
    brain_dir = cfg.brain_dir
    brain_dir.mkdir()
    (brain_dir / "Brief.md").write_text("---\nupdated: 2026-01-01\n---\nold brief\n")
    (brain_dir / "Map - Engine.md").write_text("---\nupdated: 2026-01-01\n---\nengine map\n")
    seen = {}

    def agent(role, spec):
        seen[role] = sorted(p.name for p in (spec.workdir / "ctx" / "brain").iterdir())
        assert "ctx/brain/ first" in (spec.workdir / "ctx" / "prompt.md").read_text()
        if role == "builder":
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(BRIEF)
            (spec.workdir / "out" / "brain" / "Notes.md").write_text(BRIEF)  # not an allowed name
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature", brain_areas=["Engine", "Missing"])
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge"
    assert seen["builder"] == ["Brief.md", "Map - Engine.md"]
    assert (cfg.brain_pending_dir / t.id / "Brief.md").read_text() == BRIEF
    assert not (cfg.brain_pending_dir / t.id / "Notes.md").exists()
    assert "old brief" in (brain_dir / "Brief.md").read_text()  # unchanged until merged
    assert any("Notes.md" in ev["message"] for ev in e.store.events(100) if ev["kind"] == "brain_rejected")

    assert e.merge(t)
    assert e.board.get(t.id).status == "done"
    assert [r["kind"] for r in e.store.resolutions(ticket_id=t.id)] == ["none"]  # clean merge recorded (T-070)
    assert (brain_dir / "Brief.md").read_text() == BRIEF
    assert not (cfg.brain_pending_dir / t.id).exists()
    log = (brain_dir / "Log.md").read_text()
    assert f"[[{t.id}]] Add feature" in log


def test_staged_notes_reach_reviewer_and_rerun_but_not_other_tickets(cfg):
    seen = {}
    bounced = []

    def agent(role, spec):
        staged = spec.workdir / "ctx" / "brain-staged"
        prompt = (spec.workdir / "ctx" / "prompt.md").read_text()
        seen.setdefault(role, []).append((sorted(p.name for p in staged.iterdir()) if staged.is_dir() else None,
                                          "ctx/brain-staged/" in prompt))
        if role == "builder" and not bounced:
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(BRIEF)
        if role == "reviewer" and not bounced:
            assert (staged / "Brief.md").read_text() == BRIEF
            bounced.append(True)
            write_result(spec, {"status": "success", "verdict": "changes_requested", "summary": "more"})
            return
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert seen["reviewer"][0] == (["Brief.md"], True)  # reviewer: staged notes, named in the prompt
    assert seen["builder"][0] == (None, False)  # first run: nothing staged yet
    assert seen["builder"][1] == (["Brief.md"], True)  # re-run after the bounce sees the earlier notes
    assert (cfg.brain_pending_dir / t.id / "Brief.md").read_text() == BRIEF  # still staged, not applied
    assert not (cfg.brain_dir / "Brief.md").exists()


def test_no_staged_notes_means_no_brain_staged_dir_or_prompt_line(cfg):
    def agent(role, spec):
        assert not (spec.workdir / "ctx" / "brain-staged").exists()
        assert "ctx/brain-staged" not in (spec.workdir / "ctx" / "prompt.md").read_text()
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"


def test_staged_copy_failure_only_logs_and_run_goes_on(cfg, monkeypatch):
    from koi import brain

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(brain, "copy_staged", boom)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert any(ev["kind"] == "brain_error" and "staged" in ev["message"] for ev in e.store.events(100))


def test_brain_failure_never_blocks_merge(cfg, monkeypatch):
    from koi import brain

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(brain, "after_merge", boom)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    assert e.board.get(t.id).status == "done"


def test_brain_disabled_adds_nothing(cfg):
    cfg.brain.enabled = False
    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Brief.md").write_text(BRIEF)

    def agent(role, spec):
        assert not (spec.workdir / "ctx" / "brain").exists()
        assert not (spec.workdir / "ctx" / "brain-staged").exists()
        assert "ctx/brain" not in (spec.workdir / "ctx" / "prompt.md").read_text()
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    (cfg.brain_pending_dir / t.id).mkdir(parents=True)  # even with notes staged, nothing is copied
    (cfg.brain_pending_dir / t.id / "Brief.md").write_text(BRIEF)
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    assert not (cfg.brain_dir / "Log.md").exists()


def test_planner_brain_areas_land_in_meta_and_drive_assemble(cfg):
    cfg.workflow = old_roles()
    (cfg.brain_dir).mkdir()
    (cfg.brain_dir / "Brief.md").write_text("---\nupdated: 2026-01-01\n---\nb\n")
    for a in ("Engine", "Board"):
        (cfg.brain_dir / f"Map - {a}.md").write_text(f"---\nupdated: 2026-01-01\n---\n{a}\n")
    seen = {}

    def agent(role, spec):
        brain = spec.workdir / "ctx" / "brain"
        seen[role] = sorted(p.name for p in brain.iterdir()) if brain.exists() else []
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "summary": "plan",
                                "brain_areas": ["Board", "../evil", "Board", 5, {"x": 1}]}, "# plan\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).meta["brain_areas"] == ["Board", "5"]
    assert seen["programmer"] == ["Brief.md", "Map - Board.md"]


def test_split_ticket_keeps_brain_areas(cfg):
    def agent(role, spec):
        if role == "builder":
            (spec.workdir / "out" / "tickets" / "01-a.md").write_text(
                "---\ntitle: A\nbrain_areas: [Engine, 'a/b']\n---\n## Goal\nx\n")
            write_result(spec, {"status": "success", "summary": "split"}, "# split\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Big")
    run_until_quiet(e)
    kids = [x for x in e.board.tickets() if x.meta.get("parent") == t.id]
    assert kids and kids[0].meta["brain_areas"] == ["Engine"]


def test_planner_prompt_flags_missing_brain_only(cfg):
    cfg.workflow = old_roles()
    prompts_seen = {}

    def agent(role, spec):
        prompts_seen.setdefault(role, (spec.workdir / "ctx" / "prompt.md").read_text())
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert "no brain yet" in prompts_seen["planner"]
    assert "no brain yet" not in prompts_seen["programmer"]

    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Brief.md").write_text("---\nupdated: 2026-01-01\n---\nb\n")
    prompts_seen.clear()
    e.board.create("Another")
    run_until_quiet(e)
    assert "no brain yet" not in prompts_seen["planner"]

    cfg.brain.enabled = False
    (cfg.brain_dir / "Brief.md").unlink()
    prompts_seen.clear()
    e.board.create("Third")
    run_until_quiet(e)
    assert "no brain yet" not in prompts_seen["planner"]


def test_planner_large_coding_ticket_is_stored_as_medium(cfg):
    cfg.workflow = old_roles()
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "complexity": "large",
                                "summary": "plan"}, "# plan\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Big idea")
    e.tick()  # start planner
    e.tick()  # collect result
    assert e.board.get(t.id).meta["complexity"] == "medium"


def test_split_children_large_is_clamped_small_and_medium_kept(cfg):
    def splitter(role, spec):
        if role == "builder":
            d = spec.workdir / "out" / "tickets"
            (d / "01-big.md").write_text("---\ntitle: Huge\nrole: programmer\ncomplexity: large\n---\n## Plan\nx\n")
            (d / "02-ui.md").write_text("---\ntitle: Screen\nrole: uiux\ncomplexity: medium\n---\n## Plan\ny\n")
            (d / "03-tiny.md").write_text("---\ntitle: Tiny\nrole: programmer\ncomplexity: small\n---\n## Plan\nz\n")
            write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(cfg, splitter)
    goal = e.board.create("Big goal")
    e.tick()
    e.tick()
    assert e.board.get(goal.id).status == "split"
    got = {x.title: x.meta["complexity"] for x in e.board.tickets() if x.meta.get("parent") == goal.id}
    assert got == {"Huge": "medium", "Screen": "medium", "Tiny": "small"}


def test_planner_ticket_inherited_large_is_clamped(cfg):
    cfg.workflow = old_roles()
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "summary": "plan"}, "# plan\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Rated large by a human", complexity="large")
    e.tick()
    e.tick()
    assert e.board.get(t.id).meta["complexity"] == "medium"


def test_every_role_prompt_mentions_the_brain():
    from koi import prompts
    for role in ("planner", "programmer", "uiux", "reviewer", "tester"):
        text = prompts.system_prompt(role)
        assert "ctx/brain" in text
        assert "Brief.md" in text
    assert "stale map rows" in prompts.system_prompt("reviewer")
    assert "ctx/brain-staged/" in prompts.system_prompt("reviewer")
    for role in ("programmer", "uiux", "tester"):
        assert "ctx/brain-staged/" in prompts.system_prompt(role)
    assert "brain_areas" in prompts.system_prompt("planner")


def test_commits_are_authored_by_plain_koi_for_every_role(cfg):
    cfg.git.commit_identity = "koi-author"  # the pre-T-208 behaviour
    specs = []

    def agent(role, spec):
        specs.append(spec)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert {s.role for s in specs} == {"builder", "reviewer"}
    for s in specs:
        assert s.env["GIT_AUTHOR_NAME"] == "koi", s.role
        assert s.env["GIT_COMMITTER_NAME"] == "koi", s.role
        assert s.env["GIT_AUTHOR_EMAIL"] == "koi@localhost"
        assert s.env["GIT_COMMITTER_EMAIL"] == "koi@localhost"
        assert s.env["KOI_ROLE"] == s.role  # the role is still recorded, just not in the commit name


def test_brain_not_updated_event_when_coding_run_stages_nothing(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"  # a warning, never a block
    ev = [x for x in e.store.events(200) if x["kind"] == "brain_not_updated"]
    assert len(ev) == 1 and "builder" in ev[0]["message"]


def test_no_brain_not_updated_event_when_notes_staged(cfg):
    def agent(role, spec):
        if role == "builder":
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(BRIEF)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert not [x for x in e.store.events(200) if x["kind"] == "brain_not_updated"]


def test_brain_warning_after_merge_for_broken_links_and_big_notes(cfg):
    def agent(role, spec):
        if role == "builder":
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(
                "---\nupdated: 2026-12-08\n---\n[[Map - Gone]] [[T-001]]\n" + "line\n" * 50)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    assert e.board.get(t.id).status == "done"  # warnings never block the merge
    ev = [x for x in e.store.events(200) if x["kind"] == "brain_warning"]
    assert len(ev) == 1
    assert "Brief: [[Map - Gone]]" in ev[0]["message"] and "T-001" not in ev[0]["message"]
    assert "Brief is near the 60-line limit" in ev[0]["message"]


def test_no_brain_warning_after_merge_for_full_archives(cfg):
    from koi import ops
    cfg.brain_dir.mkdir(parents=True, exist_ok=True)
    for name in ("Decisions 2026-12 part 3", "Log 2026-11"):
        (cfg.brain_dir / f"{name}.md").write_text("- 2026-12-01 line\n" * 59)
    e = make_engine(cfg, happy_agent)
    ops._brain_warnings(cfg, e.store, "T-1")
    assert not [x for x in e.store.events(50) if x["kind"] in ("brain_warning", "brain_error")]
    (cfg.brain_dir / "Decisions.md").write_text("- 2026-12-01 line\n" * 55)  # a live note still warns
    ops._brain_warnings(cfg, e.store, "T-1")
    (ev,) = [x for x in e.store.events(50) if x["kind"] == "brain_warning"]
    assert ev["message"].startswith("Decisions is near the 60-line limit")


def test_brain_unstage_and_partial_decisions_through_the_engine(cfg):
    pend = cfg.brain_pending_dir
    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Decisions.md").write_text("---\nupdated: 2026-01-01\n---\n- keep me\n")

    def agent(role, spec):
        out = spec.workdir / "out" / "brain"
        if role == "builder":
            (out / "Brief.md").write_text(BRIEF)
            (out / "Decisions.md").write_text("- new line\n")
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    e.stage_brain(t.id, _write_out(cfg, {"Brief.md": BRIEF, "Decisions.md": "- new line\n"}), "builder")
    assert (pend / t.id / "Brief.md").exists()
    e.stage_brain(t.id, _write_out(cfg, {"Brief.md.delete": ""}), "builder")
    assert not (pend / t.id / "Brief.md").exists()
    assert any(ev["kind"] == "brain_unstaged" for ev in e.store.events(100))
    e.apply_brain(e.board.get(t.id))
    text = (cfg.brain_dir / "Decisions.md").read_text()
    assert "- keep me" in text and "- new line" in text
    assert not (cfg.brain_dir / "Brief.md").exists()


def _write_out(cfg, files):
    d = cfg.dir / "tmp-out-brain"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    for k, v in files.items():
        (d / k).write_text(v)
    return d


def test_oversize_brain_note_is_split_not_rejected(cfg):
    from koi import ops
    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Map.md").write_text("---\nupdated: 2026-12-08\n---\n# Map\n[[Brief]]\n")
    (cfg.brain_dir / "Brief.md").write_text("---\nupdated: 2026-12-08\n---\n# Brief\n[[Map]]\n")
    big = "---\nupdated: 2026-12-08\ntags: [x]\n---\n# Engine\n\n" + "".join(f"- fact {i} [[Map]]\n" for i in range(80))

    def agent(role, spec):
        if role == "builder":
            (spec.workdir / "out" / "brain" / "Map - Engine.md").write_text(big)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    kinds = [ev["kind"] for ev in e.store.events(200)]
    assert "brain_split" in kinds and "brain_rejected" not in kinds
    assert "split Map - Engine" in ops.decisions_text(e.store, t.id)
    pend = cfg.brain_pending_dir / t.id
    assert len(list(pend.glob("*.md"))) > 1
    assert e.merge(e.board.get(t.id))
    from koi import brain
    assert (cfg.brain_dir / "Map - Engine.md").is_file() and brain.broken_links(cfg.brain_dir) == []


def test_merge_with_oversize_log_records_brain_archived_event(cfg):
    cfg.brain_dir.mkdir()
    for n in ("Map", "Brief"):
        (cfg.brain_dir / f"{n}.md").write_text(f"---\nupdated: 2026-12-08\n---\n# {n}\n[[Brief]]\n")
    entries = "".join(f"- 2026-12-01 [[T-{i}]] entry {i}\n" for i in range(80))
    (cfg.brain_dir / "Log.md").write_text("---\nupdated: 2026-12-01\n---\n# Log\n\n" + entries)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    assert "brain_archived" in [ev["kind"] for ev in e.store.events(300)]
