"""Damage gate before review: unrelated deletions go back to the coding role (T-390)."""

from koi import damage_report
from koi.workflow import preset

from conftest import git, write_result
from engine_helpers import _planned, happy_agent, make_engine, run_until_quiet

OLD = "".join(f"x{i} = {i}\n" for i in range(60))


def agent(runs):
    """A programmer/uiux/builder whose Nth run does runs[N] = (file contents or None to delete, extra result keys)."""
    left = list(runs)

    def script(role, spec):
        if role not in ("programmer", "uiux", "builder"):
            return happy_agent(role, spec)
        files, extra = left.pop(0)
        repo = spec.workdir / "repo"
        for name, text in {"feature.py": f"# {spec.run_id}\n", **files}.items():
            (repo / name).unlink() if text is None else (repo / name).write_text(text)
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", f"{spec.ticket_id}: work", cwd=repo)
        (spec.workdir / "out" / "proof").mkdir(parents=True, exist_ok=True)
        (spec.workdir / "out" / "proof" / "run.txt").write_text("$ python feature.py\nhi\n")
        write_result(spec, {"status": "success", "summary": "built", **extra})
    return script


def run(cfg, runs, **meta):
    (cfg.repo / "old.py").write_text(OLD)
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "old", cwd=cfg.repo)
    e = make_engine(cfg, agent(runs))
    t = _planned(e)
    e.board.update(t.id, **{"touches": ["feature.py"], **meta})
    run_until_quiet(e)
    return e, e.board.get(t.id)


def roles(e):
    return [r for r, _ in e.runner.started]


def choices(e, tid):
    return [d["choice"] for d in reversed(e.store.decisions(tid)) if d["kind"] == "damage"]


def notes(e, tid):
    return "\n".join(p.read_text() for p in e.board.handoffs(tid) if p.name.endswith("coordinator.md"))


def test_unrelated_deletion_goes_back_before_review(cfg):
    e, t = run(cfg, [({"old.py": None}, {}), ({"old.py": OLD}, {})])
    assert t.status == "ready_to_merge"
    assert roles(e)[:3] == ["builder", "builder", "reviewer"]
    assert choices(e, t.id) == ["sent back"] and "old.py: file deleted" in notes(e, t.id)
    rows = e.store.damage_rows()
    assert [(r["unrelated"], r["sent_back"]) for r in rows] == [(1, 1), (0, 0)]
    assert e.store.run(rows[0]["run_id"])["quality"] == 0
    rep = damage_report.report(cfg, e.store, e.board.tickets())
    assert rep["tickets"][0]["sent_back"] == 1 and rep["tickets"][0]["outside_lines"] == 0


def test_a_reason_lets_it_pass_and_holds_for_the_next_role(cfg):
    why = "feature.py replaces old.py"
    e, t = run(cfg, [({"old.py": None}, {"removal_reason": why}), ({}, {})], then_roles=["uiux"])
    assert t.status == "ready_to_merge" and roles(e)[:3] == ["builder", "uiux", "reviewer"]
    assert choices(e, t.id) == ["kept"] and why in notes(e, t.id) and t.meta["removal_ok"] == ["old.py"]


def test_named_file_no_plan_and_limit_off_pass(cfg):
    e, t = run(cfg, [({"old.py": None}, {})], touches=["feature.py", "old.py"])
    assert t.status == "ready_to_merge" and choices(e, t.id) == []


def test_ticket_without_touches_passes(cfg):
    e, t = run(cfg, [({"old.py": None}, {})], touches=[], role="uiux")  # the builder needs a reason: `unplanned` below
    assert t.status == "ready_to_merge" and choices(e, t.id) == [] and e.store.damage_rows()[0]["planned"] == 0


def test_limit_zero_only_measures(cfg):
    cfg.code.max_unrelated_lines = 0
    e, t = run(cfg, [({"old.py": None}, {})])
    assert t.status == "ready_to_merge" and choices(e, t.id) == ["noted"]
    row = e.store.damage_rows()[0]
    assert (row["unrelated"], row["sent_back"]) == (1, 0)
    assert damage_report.harm(cfg, e.store, e.board.tickets()) == {row["run_id"]: 0.5}


def test_measuring_error_never_holds_a_ticket(cfg, monkeypatch):
    from koi import damage
    monkeypatch.setattr(damage, "measure", lambda *a: 1 / 0)
    e, t = run(cfg, [({"old.py": None}, {})])
    assert t.status == "ready_to_merge"
    assert e.store.db.execute("SELECT COUNT(*) FROM events WHERE kind = 'damage_error'").fetchone()[0] == 1


def test_builder_cannot_widen_a_plan_by_listing_what_it_changed(cfg):
    e = make_engine(cfg, agent([]))
    t = e.board.create("Job", status="in_progress", role="programmer", touches=["feature.py"], branch="koi/x")
    seen = []
    e._after_coding = lambda t, *a: seen.append((t.touches, t.meta.get("plan_touches")))
    out = cfg.repo.parent / "wd"
    (out / "out").mkdir(parents=True)
    e._after_builder(t, {"touches": ["feature.py", "old.py"], "kind": "bug", "caused_by": "T-900"}, out, 1)
    assert seen == [(["feature.py", "old.py"], ["feature.py"])]
    assert e.board.get(t.id).meta["caused_by"] == "T-900"


def unplanned(cfg, runs, status="backlog", **meta):
    """A ticket no planner named files for, built by the builder."""
    (cfg.repo / "old.py").write_text(OLD)
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "old", cwd=cfg.repo)
    cfg.workflow = preset("default")
    e = make_engine(cfg, agent(runs))
    t = e.board.create("Job", status=status, **meta)
    run_until_quiet(e)
    return e, e.board.get(t.id)


def test_builder_cannot_approve_a_deletion_by_listing_the_file(cfg):
    both = {"touches": ["feature.py", "old.py"]}
    e, t = unplanned(cfg, [({"old.py": None}, both), ({}, both), ({"old.py": OLD}, both)])
    assert roles(e)[:4] == ["builder", "builder", "builder", "reviewer"]  # listing it again does not help either
    assert t.touches == ["feature.py", "old.py"] and t.meta["plan_touches"] == []
    assert choices(e, t.id) == ["sent back", "sent back"] and "old.py: file deleted" in notes(e, t.id)
    rows = e.store.damage_rows()
    assert [(r["planned"], r["outside_files"], r["outside_lines"], r["sent_back"]) for r in rows] == \
        [(0, 1, 0, 1), (0, 1, 0, 1), (0, 0, 0, 0)]
    assert damage_report.report(cfg, e.store, e.board.tickets())["tickets"][0]["outside_lines"] is None  # n/a


def test_builder_of_a_planned_ticket_without_touches_is_held_too(cfg):
    e, t = unplanned(cfg, [({"old.py": None}, {"touches": ["old.py"]}), ({"old.py": OLD}, {})],
                     status="planned", role="programmer")
    assert choices(e, t.id) == ["sent back"] and t.meta["plan_touches"] == []


def test_builder_without_a_plan_may_delete_with_a_reason(cfg):
    why = "feature.py replaces old.py"
    e, t = unplanned(cfg, [({"old.py": None}, {"touches": ["old.py"], "removal_reason": why})])
    assert roles(e)[:2] == ["builder", "reviewer"] and choices(e, t.id) == ["kept"]


def test_builder_without_a_plan_may_rewrite_what_it_lists(cfg):
    e, t = unplanned(cfg, [({"old.py": "x = 1\n"}, {"touches": ["feature.py", "old.py"]})])
    assert roles(e)[:2] == ["builder", "reviewer"] and choices(e, t.id) == []


def test_builder_rewriting_a_file_it_did_not_list_goes_back(cfg):
    listed = {"touches": ["feature.py"]}
    e, t = unplanned(cfg, [({"old.py": "x = 1\n"}, listed), ({"old.py": OLD}, listed)])
    assert choices(e, t.id) == ["sent back"]


def test_ticket_touches_from_before_the_build_are_the_plan(cfg):
    e, t = unplanned(cfg, [({"old.py": None}, {"touches": ["feature.py"]})], touches=["feature.py", "old.py"])
    assert t.meta["plan_touches"] == ["feature.py", "old.py"] and choices(e, t.id) == []


def test_a_new_planner_plan_replaces_the_old_one(cfg):
    e = make_engine(cfg, agent([]))
    t = e.board.create("Job", touches=["a.py"], plan_touches=["a.py"])
    out = cfg.repo.parent / "wd"
    (out / "out").mkdir(parents=True)
    e._after_planner(t, {"touches": ["b.py"]}, out)
    assert e.board.get(t.id).meta["plan_touches"] == ["b.py"]
