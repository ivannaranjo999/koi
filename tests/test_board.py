import pytest

from koi.board import Board, normalize_id, parse, render


def test_create_get_update_roundtrip(tmp_path):
    b = Board(tmp_path / "board")
    t = b.create("Add usage parser", priority=2)
    assert t.id == "T-001"
    assert t.path.name == "T-001-add-usage-parser.md"
    assert b.next_id() == "T-002"
    t2 = b.update("1", status="planned", log="planner: plan ready")
    assert t2.status == "planned"
    again = b.get("T-001")
    assert again.status == "planned"
    assert "planner: plan ready" in again.body
    assert again.priority == 2


def test_human_edits_survive_coordinator_update(tmp_path):
    b = Board(tmp_path / "board")
    t = b.create("Thing")
    t.path.write_text(t.path.read_text().replace("## Goal\nThing", "## Goal\nThing, edited by a human"))
    b.update(t.id, status="planned", log="x")
    assert "edited by a human" in b.get(t.id).body


def test_unknown_status_rejected(tmp_path):
    b = Board(tmp_path / "board")
    t = b.create("Thing")
    with pytest.raises(ValueError):
        b.update(t.id, status="nope")


def test_parse_render_and_dates():
    meta, body = parse("---\nid: T-001\ncreated: 2026-12-08\n---\n\nhello\n")
    assert meta["created"] == "2026-12-08"
    assert parse(render(meta, body)) == (meta, body)


def test_broken_ticket_ignored(tmp_path):
    b = Board(tmp_path / "board")
    b.create("Good")
    (b.root / "T-002-bad.md").write_text("---\n: [\n---\n")
    assert [t.id for t in b.tickets()] == ["T-001"]


def test_handoffs_numbered(tmp_path):
    b = Board(tmp_path / "board")
    b.create("x")
    b.add_handoff("T-001", "planner", "a")
    b.add_handoff("T-001", "programmer", "b")
    assert [p.name for p in b.handoffs("T-001")] == ["01-planner.md", "02-programmer.md"]


@pytest.mark.parametrize("raw,expected", [("7", "T-007"), ("t-12", "T-012"), ("T012", "T-012"), ("T-001", "T-001")])
def test_normalize_id(raw, expected):
    assert normalize_id(raw) == expected


def test_touches_property(tmp_path):
    from koi.board import Board
    b = Board(tmp_path)
    assert b.create("a").touches == []
    assert b.create("b", touches="src/a.py").touches == ["src/a.py"]
    assert b.create("c", touches=[" x/* ", ""]).touches == ["x/*"]


BROKEN = "---\nid: T-061\ntitle: Fix: the thing\nstatus: backlog\n---\n\n## Goal\nx\n"


def test_broken_header_reserves_id_and_is_listed(tmp_path):
    b = Board(tmp_path)
    b.ensure()
    (tmp_path / "T-061-fix.md").write_text(BROKEN)
    assert b.tickets() == []
    assert b.next_id() == "T-062"
    [bad] = b.broken()
    assert bad.file == "T-061-fix.md" and bad.line == 3
    assert bad.describe().startswith("broken: T-061-fix.md, line 3: ")
    with pytest.raises(ValueError, match="broken: T-061-fix.md"):
        b.get("T-061")
    assert b.create("next").id == "T-062"


def test_counter_and_handoffs_reserve_ids(tmp_path):
    b = Board(tmp_path)
    t = b.create("one")
    assert (tmp_path / ".next_id").read_text().strip() == "1"
    t.path.unlink()
    assert b.next_id() == "T-002"  # no reuse after delete
    (tmp_path / ".next_id").unlink()
    assert b.next_id() == "T-001"
    b.add_handoff("T-007", "planner", "x")
    assert b.next_id() == "T-008"


def test_odd_titles_round_trip(tmp_path):
    b = Board(tmp_path)
    for title in ["a: b", "# not a comment", 'say "hi" and \'yo\'', "- dash", "[list] {map}", "x: y: z #w"]:
        t = b.create(title)
        b.update(t.id, status="planned")
        assert b.get(t.id).title == title
    assert b.broken() == []


def test_custom_workflow_stage_is_a_valid_status(tmp_path):
    b = Board(tmp_path / "board", stages=["backlog", "design", "done"])
    b.ensure()
    t = b.create("x", "## Goal\nx\n", status="backlog")
    assert b.update(t.id, status="design").status == "design"
    with pytest.raises(ValueError):
        b.update(t.id, status="nope")
    with pytest.raises(ValueError):
        Board(tmp_path / "board").update(t.id, status="design")  # default board: unknown


def test_kind_defaults_to_feature_and_is_written_on_create(tmp_path):
    b = Board(tmp_path / "board")
    t = b.create("Plain idea")
    assert t.kind == "feature" and t.meta["kind"] == "feature"
    assert "kind: feature" in t.path.read_text()
    bug = b.create("Crash on save", kind="bug")
    assert bug.kind == "bug" and b.get(bug.id).kind == "bug"


def test_create_rejects_unknown_kind(tmp_path):
    with pytest.raises(ValueError, match="kind must be"):
        Board(tmp_path / "board").create("x", kind="epic")


def test_missing_or_unknown_kind_reads_as_feature(tmp_path):
    b = Board(tmp_path / "board")
    old = b.create("Old ticket")
    text = old.path.read_text().replace("kind: feature\n", "")  # a board from before the kind field
    old.path.write_text(text)
    assert "kind:" not in text and b.get(old.id).kind == "feature"
    old.path.write_text(text.replace("---\n", "---\nkind: epic\n", 1))
    assert b.get(old.id).kind == "feature"
    assert [t.kind for t in b.tickets()] == ["feature"]


def test_normalize_kind_and_update_validation(tmp_path):
    from koi.board import KINDS, normalize_kind
    assert KINDS == ("feature", "bug", "chore")
    assert normalize_kind(" Bug ") == "bug" and normalize_kind("nope") is None and normalize_kind(None) is None
    b = Board(tmp_path / "board")
    t = b.create("Tidy up")
    assert b.update(t.id, kind="chore").kind == "chore"
    with pytest.raises(ValueError):
        b.update(t.id, kind="urgent")
    assert b.get(t.id).kind == "chore"


def test_split_summary_and_children(tmp_path):
    b = Board(tmp_path / "t")
    b.ensure()
    p = b.create("Big", status="split")
    b.create("A", status="done", parent=p.id)
    b.create("B", status="planned", parent=p.id)
    assert [c.id for c in b.children(p.id)] == ["T-002", "T-003"]
    assert b.split_summary(b.get(p.id)) == "split into T-002, T-003, 1 of 2 done"
    assert b.split_summary(b.get("T-002")) is None


def test_header_cache_is_keyed_by_text_and_returns_copies(tmp_path):
    """T-391: parsed headers are cached by their exact text; a changed file is parsed again, and changing a
    ticket's meta never changes the cache."""
    b = Board(tmp_path)
    t = b.create("One")
    first = b.get(t.id)
    first.meta["title"] = "changed in memory"
    first.meta.setdefault("tags", []).append("x")
    again = b.get(t.id)
    assert again.title == "One" and "tags" not in again.meta
    b.update(t.id, status="review")
    assert b.get(t.id).status == "review"


def test_broken_header_still_reports_line(tmp_path):
    b = Board(tmp_path)
    (tmp_path / "T-001-bad.md").write_text("---\nid: T-001\ntitle: [unclosed\n---\nbody\n")
    broken = b.broken()
    assert len(broken) == 1 and broken[0].line and b.tickets() == []
    assert len(b.broken()) == 1  # cached errors are raised again
