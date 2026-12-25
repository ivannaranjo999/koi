"""Ticket ids are `T-` and the plain number; tickets of older boards keep their padded id (T-127)."""
import pytest

from koi import cli, config as config_mod, drop_ops, projects, ticket_ids
from koi.board import Board
from koi.store import Store


def _file(board, tid, extra="", name=None):
    board.ensure()
    path = board.root / f"{name or tid}-x.md"
    path.write_text(f"---\nid: {tid}\ntitle: {tid}\nstatus: planned\n{extra}---\n\n## Goal\nx\n")
    return path


@pytest.fixture
def old(tmp_path):
    """A board of an older koi: padded ids up to T-009."""
    b = Board(tmp_path / "board")
    _file(b, "T-003")
    _file(b, "T-009", "depends_on: [T-003]\n")
    return b


@pytest.mark.parametrize("last,new", [(None, "T-1"), (22, "T-23"), (99, "T-100"), (999, "T-1000"), (14232, "T-14233")])
def test_new_ids_are_plain_numbers(tmp_path, last, new):
    b = Board(tmp_path / "board")
    b.ensure()
    if last:
        b.counter_path.write_text(f"{last}\n")
    t = b.create("a")
    assert t.id == new and t.path.name == f"{new}-a.md" and b.get(new).id == new


def test_old_tickets_keep_their_id_and_new_ones_go_on(old):
    assert old.create("next").id == "T-10"
    assert [t.id for t in old.tickets()] == ["T-003", "T-009", "T-10"] and old.broken() == []


@pytest.mark.parametrize("typed", ["3", "t3", "T-3", "T-003", " t-03 "])
def test_every_spelling_finds_the_ticket(tmp_path, old, typed):
    new = Board(tmp_path / "new")
    _file(new, "T-3")
    assert old.resolve(typed) == old.get(typed).id == "T-003"
    assert new.resolve(typed) == new.get(typed).id == "T-3"


def test_one_ticket_is_never_a_prefix_of_another(tmp_path):
    b = Board(tmp_path / "board")
    for n in (1, 12, 123):
        _file(b, f"T-{n}")
        b.add_handoff(f"T-{n}", "planner", str(n))
    assert [b.get(str(n)).id for n in (1, 12, 123)] == ["T-1", "T-12", "T-123"]
    assert [b.handoffs(f"T-{n}")[0].read_text() for n in (1, 12, 123)] == ["1", "12", "123"]
    with pytest.raises(KeyError):
        b.get("T-13")


def test_references_get_the_real_id(old):
    _file(old, "T-10", "depends_on: [T-3, T-009]\nships_with: T-9\nparent: 3\ncaused_by: T-77\n")
    for t in (old.get("T-10"), old.tickets()[-1]):
        assert t.depends_on == ["T-003", "T-009"] and t.ships_with == ["T-009"]
        assert t.meta["parent"] == "T-003" and t.meta["caused_by"] == "T-77"
    assert [c.id for c in old.children("T-3")] == ["T-10"]


def test_the_file_name_decides_the_spelling(old):
    _file(old, "T-7", name="T-007")
    assert old.get("7").id == "T-007" and "T-007" in [t.id for t in old.tickets()]


def test_both_spellings_of_a_number_are_two_files_for_one_ticket(old):
    second = _file(old, "T-3")
    assert [b.path for b in old.broken()] == [second] and old.get("T-3").id == "T-003"
    (old.root / "T-003-x.md").write_text("no header\n")  # a broken file hides nothing
    assert old.get("T-003").id == old.resolve("T-003") == "T-3"
    second.unlink()
    assert old.resolve("3") == "T-003" and old.next_id() == "T-10"


def test_handoffs_stay_in_the_folder_of_the_old_id(old):
    old.add_handoff("T-3", "planner", "x")
    assert (old.handoffs_dir / "T-003" / "01-planner.md").is_file() and len(old.handoffs("3")) == 1


def test_without_takes_any_spelling(old):
    drop_ops.without(old, "9", "3")
    assert old.get("T-9").depends_on == []


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def test_commands_find_an_old_ticket_by_its_short_number(proj, capsys):
    cfg = proj
    b, store = Board.for_config(cfg), Store(cfg.db_path)
    _file(b, "T-003")
    store.add_run("T-003", "builder", "opus")
    assert cli.main(["logs", "3", "--list"]) == 0
    assert "T-003" in capsys.readouterr().out
    assert cli.main(["idea", "next", "--depends", "3"]) == 0
    assert b.get("4").id == "T-4" and b.get("4").depends_on == ["T-003"]
    assert cli.main(["show", "T-3"]) == 0
    assert "T-003" in capsys.readouterr().out


def test_ids_sort_by_number():
    ids = ["T-1000", "T-10", "T-009", "T-9", "T-100", "T-2"]
    assert sorted(ids, key=ticket_ids.sort_key) == ["T-2", "T-009", "T-9", "T-10", "T-100", "T-1000"]
    assert ticket_ids.normalize_id("release") == "RELEASE" and ticket_ids.number("DATA") == 0
