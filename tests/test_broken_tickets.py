"""Ticket files without a usable header, and two files for one number (T-397): reported, never a card."""
import pytest

from koi import doctor
from koi.board import Board, BrokenTicketError
from koi.store import Store


@pytest.fixture
def board(cfg):
    b = Board.for_config(cfg)
    b.ensure()
    return b


@pytest.mark.parametrize("text, error", [
    ("## Notes\nappended by hand\n", "no header"),
    ("", "no header"),
    ("---\nid: T-384\ntitle: never closed\n", "no header"),
    ("---\ntitle: x\n---\nbody\n", "no id"),
    ("---\nid:\ntitle: x\n---\nbody\n", "no id"),
    ("---\nid: T-385\ntitle: x\n---\nbody\n", "T-385 does not match"),
])
def test_unusable_file_is_broken_not_a_card(board, text, error):
    (board.root / "T-384.md").write_text(text)
    assert board.tickets() == []
    [bad] = board.broken()
    assert bad.file == "T-384.md" and error in bad.error and bad.hint
    with pytest.raises(BrokenTicketError, match="broken: T-384.md"):
        board.get("T-384")
    assert board.next_id() == "T-385"


def test_headerless_file_next_to_the_real_ticket(board):
    real = board.create("real")
    for name in ("T-001.md", "T-001-aaa.md"):  # sorts after and before the real file
        stray = board.root / name
        stray.write_text("notes\n")
        assert [t.path for t in board.tickets()] == [real.path]
        assert board.get("T-001").path == real.path
        [bad] = board.broken()
        assert bad.file == name and real.path.name in bad.error and real.path.name in bad.hint
        stray.unlink()


def test_second_valid_file_is_reported_and_listed_once(board):
    first = board.create("aaa")
    (board.root / "T-001-bbb.md").write_text(first.text())
    assert [t.path for t in board.tickets()] == [first.path] and board.get("T-001").path == first.path
    [bad] = board.broken()
    assert bad.file == "T-001-bbb.md" and "second file" in bad.error and first.path.name in bad.error
    first.path.unlink()  # the other one takes over
    assert board.broken() == [] and board.get("T-001").path.name == "T-001-bbb.md"


def test_every_view_names_the_file_and_its_own_fix(cfg, board):
    board.create("real")
    (board.root / "T-001.md").write_text("notes\n")
    (board.root / "T-009.md").write_text("notes\n")
    from koi.views import status
    from koi.web.api_board import broken_row
    store = Store(cfg.db_path)
    hints = [b.hint for b in board.broken()]
    assert len(set(hints)) == 2
    [check] = doctor.check_tickets(cfg)
    texts = [status.render(cfg, store, board, alive=False), check.detail + check.fix,
             str([broken_row(b) for b in board.broken()])]
    for text in texts:
        flat = " ".join(text.split())
        assert "T-001.md" in flat and "T-009.md" in flat
        assert all(h.split(" (")[0][:30] in flat for h in hints)
    assert not check.ok


def test_show_on_a_broken_ticket_prints_the_fix(cfg, board, monkeypatch, capsys):
    from koi import cli
    (board.root / "T-387.md").write_text("notes\n")
    monkeypatch.setattr(cli, "_cfg", lambda *a, **k: cfg)
    assert cli.main(["show", "T-387"]) == 1
    err = capsys.readouterr().err
    assert "broken: T-387.md: no header" in err and "fix: add a header" in err
