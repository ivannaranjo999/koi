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
