"""A bad agent file never crashes the tick or loses the run (T-376)."""
from conftest import write_result
from engine_helpers import make_engine


def _planner(files):
    def agent(role, spec):
        if role == "planner":
            d = spec.workdir / "out" / "tickets"
            for n, text in files.items():
                (d / n).write_text(text)
            write_result(spec, {"status": "success", "summary": "split"})
    return agent


def test_unquoted_value_is_imported(cfg):
    e = make_engine(cfg, _planner({
        "01-a.md": "---\ntitle: A\nrole: programmer\nsplit_reason: T-101 part 2: storage, CLI\n---\n## Plan\nx\n",
        "02-b.md": "---\ntitle: B\nrole: programmer\n---\n## Plan\ny\n"}))
    goal = e.board.create("Big")
    e.tick(); e.tick()
    assert e.board.get(goal.id).status == "split"
    assert e.board.get("T-002").meta["split_reason"] == "T-101 part 2: storage, CLI"


def test_broken_file_keeps_run_and_names_line(cfg):
    e = make_engine(cfg, _planner({"01-a.md": "---\ntitle: A\ndepends_on: [01\n---\nx\n"}))
    goal = e.board.create("Big")
    e.tick(); e.tick()
    t = e.board.get(goal.id)
    assert t.status != "split" and not e.board.tickets()[1:]
    run = e.store.runs(goal.id)[0]
    assert "01-a.md" in str(t.meta.get("last_failure")) and "line" in str(t.meta.get("last_failure"))
    assert run["outcome"] == "bad_output"


def test_exception_in_after_planner_is_kept(cfg, monkeypatch):
    e = make_engine(cfg, _planner({}))
    def boom(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(e, "_after_planner", boom)
    goal = e.board.create("Big")
    e.tick(); e.tick()
    t = e.board.get(goal.id)
    assert t.status == "needs_human"
    assert e.store.runs(goal.id)[0]["outcome"] == "finish_error"
    assert any(d["kind"] == "finish_error" for d in e.store.decisions(goal.id))
