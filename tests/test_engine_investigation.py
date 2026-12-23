from engine_helpers import make_engine


def _run(cfg, tmp_path, result, text="root cause: X", tickets=False):
    e = make_engine(cfg, lambda r, s: None)
    t = e.board.create("Bug")
    out = tmp_path / "out"; out.mkdir(exist_ok=True)
    if text:
        (out / "investigation.md").write_text(text)
    if tickets:
        (out / "tickets").mkdir()
        (out / "tickets" / "01-a.md").write_text("---\ntitle: A\n---\nbody\n")
    e._after_planner(e.board.get(t.id), {"status": "success", **result}, tmp_path)
    return e, t.id


def test_investigation_written_before_log_and_replaced(cfg, tmp_path):
    e, tid = _run(cfg, tmp_path, {})
    body = e.board.get(tid).body
    assert "## Investigation\nroot cause: X" in body and body.index("## Investigation") < body.index("## Log")
    (tmp_path / "out" / "investigation.md").write_text("second")
    e._after_planner(e.board.get(tid), {"status": "success"}, tmp_path)
    body = e.board.get(tid).body
    assert body.count("## Investigation") == 1 and "second" in body and "root cause: X" not in body


def test_not_a_bug_goes_to_done(cfg, tmp_path):
    e, tid = _run(cfg, tmp_path, {"resolution": "not_a_bug", "summary": "works as designed"})
    t = e.board.get(tid)
    assert t.status == "done" and t.meta["resolution"] == "not_a_bug"
    assert "closed as not a bug" in t.body


def test_split_beats_resolution(cfg, tmp_path):
    e, tid = _run(cfg, tmp_path, {"resolution": "not_a_bug"}, tickets=True)
    assert e.board.get(tid).status == "split"


def test_unknown_resolution_is_planned(cfg, tmp_path):
    e, tid = _run(cfg, tmp_path, {"resolution": "bogus"}, text=None)
    t = e.board.get(tid)
    assert t.status != "done" and "resolution" not in t.meta and "## Investigation" not in t.body
