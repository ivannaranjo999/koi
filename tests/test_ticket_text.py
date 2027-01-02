"""A ticket's text after it is created: `koi set T-1 note=...` and `--from`, `koi get T-1 --description`,
`koi edit ticket T-1` (`koi.ticket_text`)."""
import io

import pytest

from koi import cli, ticket_text
from koi.board import Board
from koi.store import Store

from engine_helpers import happy_agent, make_engine


@pytest.fixture
def env(cfg):
    board = Board.for_config(cfg)
    board.ensure()
    board.create("Dark mode", body="## Goal\nA dark theme.\n\n## Acceptance criteria\n- [ ] dark\n")
    return cfg, board, Store(cfg.db_path)


@pytest.fixture
def koi(env, monkeypatch, capsys):
    cfg = env[0]
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)

    def run(*words, stdin=None):
        if stdin is not None:
            monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        try:
            code = cli.main(list(words))
        except SystemExit as e:
            code = e.code
        out = capsys.readouterr()
        return code or 0, out.out, out.err

    return run


def _file(board):
    return board.get("T-1").path.read_text()


def test_a_note_adds_one_log_line_and_nothing_else(env, koi):
    board = env[1]
    before = _file(board)
    code, out, _ = koi("set", "T-1", "note=also   on phones")
    after = _file(board)
    assert code == 0 and out == "T-1: note added\n"
    assert after.startswith(before)
    added = after[len(before):].splitlines()
    assert len(added) == 1 and added[0].endswith("human note: also on phones")


def test_a_note_works_with_other_pairs_and_one_wrong_pair_changes_nothing(env, koi):
    board = env[1]
    before = _file(board)
    for words in (("priority=9", "note=x"), ("note=x", "without=T-9"), ("note=x", "colour=red"), ("note=",)):
        assert koi("set", "T-1", *words)[0] != 0
        assert _file(board) == before
    assert koi("set", "T-1", "priority=2", "note=x")[0] == 0
    assert board.get("T-1").priority == 2 and "human note: x" in board.get("T-1").body


def test_a_closed_ticket_takes_no_note(env, koi):
    board = env[1]
    board.update("T-1", status="done")
    before = _file(board)
    code, _, err = koi("set", "T-1", "note=late")
    assert code == 1 and "only for an open ticket" in err and _file(board) == before


def test_a_note_while_an_agent_runs_says_so(env, koi):
    cfg, board, store = env
    store.add_run("T-1", "builder", "sonnet")
    code, out, _ = koi("set", "T-1", "note=more")
    assert code == 0 and "the next run gets it" in out


def test_description_round_trip(env, koi):
    board = env[1]
    board.set_body("T-1", board.get("T-1").body.replace("## Log", "## Investigation\nfound it\n\n## Log"), log="x")
    before = _file(board)
    code, out, _ = koi("get", "T-1", "--description")
    assert code == 0 and out == "## Goal\nA dark theme.\n\n## Acceptance criteria\n- [ ] dark\n"
    code, said, _ = koi("set", "T-1", "--from", "-", stdin=out)
    assert code == 0 and "unchanged" in said and _file(board) == before


def test_replace_keeps_log_investigation_decisions_fields_and_the_old_text(env, koi, tmp_path):
    cfg, board, store = env
    store.decision("start", "builder", "why", "T-1", {})
    board.set_body("T-1", board.get("T-1").body.replace("## Log", "## Investigation\nfound it\n\n## Log"), log="old line")
    old = board.get("T-1")
    new = tmp_path / "new.md"
    new.write_text("## Goal\r\nA darker theme.\r\n")
    code, out, _ = koi("set", "T-1", "--from", str(new))
    t = board.get("T-1")
    assert code == 0, out
    assert ticket_text.description(t) == "## Goal\nA darker theme."
    assert ticket_text.split(t.body)[1].startswith(ticket_text.split(old.body)[1].rstrip("\n"))
    added = t.body[len(t.body.rstrip("\n").rsplit("\n", 1)[0]):].strip()
    assert "human: text replaced" in added
    assert {k: v for k, v in t.meta.items() if k != "updated"} == {k: v for k, v in old.meta.items() if k != "updated"}
    kept = list((board.root / "old-texts" / "T-1").glob("*.md"))
    assert len(kept) == 1 and str(kept[0]) in added
    assert kept[0].read_text() == ticket_text.description(old) + "\n"
    assert len(store.decisions("T-1", 10)) == 1
    assert [x.id for x in board.tickets()] == ["T-1"]


def test_replace_keeps_the_fingerprint_of_a_ticket_koi_filed(env, koi):
    board = env[1]
    board.set_body("T-1", "\n## Goal\nx\n\nidea-id: sweep:abc\n\n## Log\n")
    assert koi("set", "T-1", "--from", "-", stdin="## Goal\ny\n")[0] == 0
    assert "idea-id: sweep:abc" in board.get("T-1").body


@pytest.mark.parametrize("text", ["", "  \n", "a\n## Log\nb", "a\n## Investigation\nb"])
def test_a_text_that_cannot_be_a_description_is_refused(env, koi, text):
    board = env[1]
    before = _file(board)
    code, _, err = koi("set", "T-1", "priority=1", "--from", "-", stdin=text)
    assert code == 1 and err and _file(board) == before


@pytest.mark.parametrize("state", ["in_progress", "review", "needs_human", "ran", "done"])
def test_replace_is_refused_once_an_agent_worked(env, koi, state):
    cfg, board, store = env
    if state == "ran":
        store.add_run("T-1", "builder", "sonnet")
    else:
        board.update("T-1", status=state)
    before = _file(board)
    code, _, err = koi("set", "T-1", "kind=chore", "note=n", "--from", "-", stdin="new")
    assert code == 1 and _file(board) == before
    if state != "done":
        assert 'koi set T-1 note="..."' in err
    assert not (board.root / "old-texts").exists()


def test_edit_ticket(env, koi, monkeypatch, tmp_path):
    board = env[1]
    script = tmp_path / "ed.sh"
    script.write_text('#!/bin/sh\necho "one more line" >> "$1"\n')
    script.chmod(0o755)
    monkeypatch.setenv("VISUAL", str(script))
    code, out, _ = koi("edit", "T-1")
    assert code == 0 and "text replaced" in out
    assert ticket_text.description(board.get("T-1")).endswith("- [ ] dark\none more line")
    board.update("T-1", status="review")
    monkeypatch.setenv("VISUAL", "false")
    code, _, err = koi("edit", "ticket", "T-1")
    assert code == 1 and "note" in err


def test_the_next_run_gets_the_note_and_the_new_text(env, koi):
    cfg, board, _ = env
    assert koi("set", "T-1", "--from", "-", stdin="## Goal\nA new goal.\n")[0] == 0
    assert koi("set", "T-1", "note=also on phones")[0] == 0
    seen = []

    def agent(role, spec):
        seen.append((spec.workdir / "ctx" / "ticket.md").read_text())
        return happy_agent(role, spec)

    engine = make_engine(cfg, agent)
    engine.tick()
    assert seen and "A new goal." in seen[0] and "human note: also on phones" in seen[0]
