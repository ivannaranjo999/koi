"""`koi todo answer`, the open questions in `koi todo`, and "waits for your answer" in ls and status (T-408)."""
import json
import sys

import pytest

from koi import cli, config, questions
from koi.board import Board

ASKED = "2026-12-23 10:00"


@pytest.fixture
def board(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local", "--yes"]) == 0
    return Board.for_config(config.load("p"))


def koi(*argv):
    return cli.main(["-p", "p", *argv])


def mk(board, status="needs_human", raw=None):
    raw = raw or [{"text": "Delete the old table?", "default": "no", "kind": "wait"},
                  {"text": "Which colour?", "default": "blue", "kind": "go"}]
    return board.create("Ticket", "", status=status, questions=questions.normalize(raw, now=ASKED)).id


def qs(board, tid):
    return {q["id"]: (q["status"], q["answer"]) for q in questions.questions(board.get(tid))}


def terminal(monkeypatch, *typed):
    """A terminal where the human types `typed`; returns the prompts shown."""
    shown, left = [], list(typed)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda text: shown.append(text) or left.pop(0))
    return shown


def test_list_shows_questions_under_actions(board, capsys):
    tid = mk(board)
    capsys.readouterr()
    assert koi("todo") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["TICKET", "Q", "KIND", "BLOCKS", "QUESTION", "DEFAULT"]
    assert lines[1].split() == [tid, "Q1", "waits", "this", "ticket", "Delete", "the", "old", "table?", "no"]
    assert lines[2].split() == [tid, "Q2", "goes", "on", "nothing", "Which", "colour?", "blue"]
    board.update(tid, human_actions=[{"id": "A1", "what": "Buy a domain", "status": "open"}])
    assert koi("todo") == 0
    out = capsys.readouterr().out
    assert out.index("Buy a domain") < out.index("QUESTION") < out.index("Delete the old")


def test_list_verbose_says_since_when_it_waits(board, capsys):
    mk(board)
    assert koi("todo", "-v") == 0
    out = capsys.readouterr().out
    assert f"waits for your answer since {ASKED}" in out and f"asked {ASKED}" in out and "blue" in out


def test_list_leaves_out_answered_and_finished(board, capsys):
    mk(board, status="done")
    tid = mk(board)
    assert koi("todo", "answer", tid, "--defaults") == 0
    capsys.readouterr()
    assert koi("todo") == 0
    got = capsys.readouterr()
    assert got.out == "" and "Nothing to do" in got.err


def test_answer_with_text_never_changes_the_status(board, capsys):
    tid = mk(board)
    assert koi("todo", "answer", tid.lower(), "q2", "dark", "green") == 0
    assert "answered Q2: dark green" in capsys.readouterr().out
    assert qs(board, tid) == {"Q1": ("open", ""), "Q2": ("answered", "dark green")}
    assert koi("todo", "answer", tid, "Q1", "Y") == 0
    assert qs(board, tid)["Q1"] == ("answered", "yes")
    assert board.get(tid).status == "needs_human"


@pytest.mark.parametrize("argv,why", [
    (["T-999", "Q1", "x"], "no ticket T-999"), (["{t}", "Q9", "x"], "no question 'Q9'"),
    (["{t}", "Q1", "maybe"], "yes/no question"), (["{t}", "Q2"], "missing answer"), (["{t}", "Q2", " "], "missing answer"),
    (["T-999", "--defaults"], "no ticket T-999"), (["DATA", "A1", "x"], "no ticket")])
def test_errors_change_nothing(board, capsys, argv, why):
    tid = mk(board)
    before = board.get(tid).path.read_text()
    assert koi("todo", "answer", *[a.format(t=tid) for a in argv]) == 1
    err = capsys.readouterr().err
    assert err.startswith("koi: ") and why in err and "nothing changed" in err
    assert board.get(tid).path.read_text() == before


def test_already_answered(board, capsys):
    tid = mk(board)
    assert koi("todo", "answer", tid, "Q2", "red") == 0
    assert koi("todo", "answer", tid, "Q2", "green") == 1
    assert "already answered; nothing changed" in capsys.readouterr().err
    assert qs(board, tid)["Q2"] == ("answered", "red")
    assert koi("todo", "answer", tid, "--defaults") == 0  # the rest
    assert koi("todo", "answer", tid, "--defaults") == 1 and "no open questions" in capsys.readouterr().err


def test_prompt_enter_takes_the_default(board, monkeypatch):
    tid = mk(board)
    shown = terminal(monkeypatch, "", "what?", "y")
    assert koi("todo", "answer", tid, "Q2") == 0
    assert "Which colour?" in shown[0] and "[blue]" in shown[0]
    assert koi("todo", "answer", tid, "Q1") == 0  # asked again after "what?"
    assert len(shown) == 3 and "(yes/no)" in shown[1]
    assert qs(board, tid) == {"Q1": ("answered", "yes"), "Q2": ("answered", "blue")}


def test_prompt_without_default_or_with_no_input(board, monkeypatch, capsys):
    tid = mk(board, raw=["Which port?"])
    shown = terminal(monkeypatch, "")
    assert koi("todo", "answer", tid, "Q1") == 1 and "missing answer" in capsys.readouterr().err
    assert koi("--no-input", "todo", "answer", tid, "Q1") == 1 and "missing answer" in capsys.readouterr().err
    assert len(shown) == 1 and qs(board, tid) == {"Q1": ("open", "")}


def test_long_yes_no_default_is_accepted(board, monkeypatch):
    tid = mk(board, raw=[{"text": "Drop it?", "default": "no, keep it", "yes_no": True}])
    terminal(monkeypatch, "")
    assert koi("todo", "answer", tid, "Q1") == 0 and qs(board, tid)["Q1"] == ("answered", "no, keep it")


def test_defaults(board, capsys):
    tid = mk(board)
    assert koi("todo", "answer", tid, "--defaults") == 0
    assert qs(board, tid) == {"Q1": ("answered", "no"), "Q2": ("answered", "blue")}
    bare = mk(board, raw=["Which port?", {"text": "Colour?", "default": "blue"}])
    assert koi("todo", "answer", bare, "--defaults") == 1
    assert "no default for Q1" in capsys.readouterr().err and qs(board, bare)["Q2"] == ("open", "")


@pytest.mark.parametrize("argv", [["answer"], ["answer", "T-1"], ["answer", "T-1", "Q1", "--defaults"],
                                  ["done", "T-1", "A1", "junk"], ["ls", "--defaults"]])
def test_usage_errors(board, argv):
    with pytest.raises(SystemExit) as e:
        koi("todo", *argv)
    assert e.value.code == 2


def test_ls_and_status_show_the_wait(board, capsys):
    tid = mk(board)
    note = f"waits for your answer since {ASKED}"
    capsys.readouterr()
    assert koi("ls") == 0 and "! you" in capsys.readouterr().out
    assert koi("ls", "--json") == 0 and json.loads(capsys.readouterr().out)[0]["note"] == note
    assert koi("status") == 0
    out = capsys.readouterr().out
    assert "! answer" in out and "needs you 2" in out  # the one that waits and the one that goes on
    board.update(tid, status="planned")  # the human let it go on without an answer
    assert koi("ls") == 0 and "! you" not in capsys.readouterr().out
    board.update(tid, status="needs_human")
    assert koi("todo", "answer", tid, "Q1", "no") == 0
    assert koi("ls", "--json") == 0 and "waits for your answer" not in capsys.readouterr().out


def test_a_running_agent_wins_over_the_wait():
    from koi.commands.answers_cmd import with_waits

    class T:
        id, status = "T-1", "needs_human"
        meta = {"questions": questions.normalize(["Port?"], now=ASKED)}

    assert with_waits({"T-1": "running: planner"}, [T]) == {"T-1": "running: planner"}
    assert with_waits({"T-1": "waits: x"}, [T]) == {"T-1": f"waits for your answer since {ASKED}"}
