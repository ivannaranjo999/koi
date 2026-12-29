"""Approval gates from the terminal: `koi get todo`, `done`, `answer`, `show`, and no skipping (T-465)."""
import json
import sys

import pytest

from koi import cli, config, gate_doctor, gates, ops, paths, places, proof
from koi.board import Board
from koi.store import Store
from koi.workflow import preset
from screens import status


@pytest.fixture
def board(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local", "--yes"]) == 0
    assert cli.main(["-p", "p", "workflow", "preset", "design"]) == 0
    return Board.for_config(config.load("p"))


def koi(*argv):
    return cli.main(["-p", "p", *argv])


def mk(board, checklist=("Real phone",), **meta):
    t = board.create("Card", "", status="approve", branch="koi/card", **meta)
    board.update(t.id, gate=gates.new_gate(None, "approve", list(checklist), None, "2026-12-23T10:00:00+00:00"))
    return t.id


def gate(board, tid):
    return board.get(tid).meta["gate"]


def shot(tid, tmp_path):
    out = tmp_path / "out" / "shots"
    out.mkdir(parents=True)
    (out / "home.png").write_bytes(b"png")
    proof.collect(tmp_path / "out", paths.proofs_dir("p") / tid, 7, "uiux")


def test_list_puts_gates_first(board, capsys):
    t = board.create("Other", "", status="needs_human")
    board.update(t.id, human_actions=[{"id": "A1", "what": "Flip a switch", "status": "open"}])
    tid = mk(board)
    capsys.readouterr()
    assert koi("get", "todo") == 0
    out = capsys.readouterr().out
    assert out.index(tid) < out.index("Flip a switch") and "koi/card" in out


def test_only_a_gate_is_not_nothing_to_do(board, capsys):
    mk(board)
    capsys.readouterr()
    assert koi("get", "todo") == 0
    assert "Nothing to do" not in "".join(capsys.readouterr())


@pytest.mark.parametrize("argv", [["describe", "todo", "{}", "g1"], ["get", "todo", "-v"]])
def test_details(board, capsys, tmp_path, argv):
    tid = mk(board)
    shot(tid, tmp_path)
    capsys.readouterr()
    assert koi(*[a.format(tid) for a in argv]) == 0
    out = capsys.readouterr().out
    assert "Real phone" in out and "koi/card" in out and "home.png" in out and "waits for your OK since" in out
    assert "2026-12-23T10:00" not in out


def test_details_say_when_pictures_are_left_out(board, capsys, tmp_path):
    tid = mk(board)
    out = tmp_path / "out" / "shots"
    out.mkdir(parents=True)
    for i in range(13):
        (out / f"phone-{i}.png").write_bytes(bytes([i]))
    proof.collect(tmp_path / "out", paths.proofs_dir("p") / tid, 7, "uiux")
    capsys.readouterr()
    assert koi("describe", "todo", tid, "G1") == 0
    assert "12 of 13 pictures" in capsys.readouterr().out


def test_done_approves_once(board, capsys):
    tid = mk(board)
    assert koi("todo", "done", tid, "G1") == 0 and gate(board, tid)["state"] == "approved"
    assert board.get(tid).status == "approve"  # the engine moves it
    assert koi("todo", "done", tid, "G1") == 1
    assert "already approved" in capsys.readouterr().err


def test_answer_keeps_the_text(board, capsys, monkeypatch):
    tid = mk(board)
    assert koi("todo", "answer", tid, "G1", "make the", "title smaller") == 0
    assert gate(board, tid)["state"] == "answered" and gate(board, tid)["text"] == "make the title smaller"
    other = mk(board)
    assert koi("todo", "answer", other, "G1") == 1 and "missing answer" in capsys.readouterr().err
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "bigger button")
    assert koi("todo", "answer", other, "G1") == 0 and gate(board, other)["text"] == "bigger button"


@pytest.mark.parametrize("argv, why", [
    (["done", "{plain}", "G1"], "does not wait for your OK"),
    (["answer", "{plain}", "G1", "x"], "does not wait for your OK"),
    (["describe", "{plain}", "G1"], "does not wait for your OK"),
    (["done", "{tid}", "G2"], "no open gate G2"),
    (["answer", "{tid}", "Q1", "x"], "no open gate Q1"),
    (["answer", "DATA", "A1", "x"], "no ticket"),
    (["apply", "{tid}", "G1"], "approval gate"),
    (["done", "T-99", "G1"], "T-99"),
])
def test_errors_change_nothing(board, capsys, argv, why):
    ids = {"tid": mk(board), "plain": board.create("Plain", "", status="planned").id}
    before = ["describe", "todo"] if argv[0] == "describe" else ["todo", argv[0]]
    assert koi(*before, *[a.format(**ids) for a in argv[1:]]) == 1
    assert why in capsys.readouterr().err and gate(board, ids["tid"])["state"] == "open"


@pytest.mark.parametrize("argv", [["answer"], ["answer", "{}"], ["answer", "{}", "G1", "--defaults"], ["done", "{}", "G1", "junk"]])
def test_usage_errors_change_nothing(board, argv):
    tid = mk(board)
    with pytest.raises(SystemExit) as e:
        koi("todo", *[a.format(tid) for a in argv])
    assert e.value.code == 2 and gate(board, tid)["state"] == "open"


def test_status_ls_show_say_it_waits(board, capsys):
    tid = mk(board)
    for argv in (["status"], ["get", "tickets"], ["get", "tickets", "-o", "json"], ["describe", tid]):
        capsys.readouterr()
        assert koi(*argv) == 0
        out = capsys.readouterr().out
        want = "! you: OK" if argv == ["get", "tickets"] else "! OK" if argv == ["status"] else "waits for your OK since"
        assert want in out, argv
        assert "2026-12-23T10:00+00:00" not in out, argv
    capsys.readouterr()
    koi("status")
    assert "needs you 1" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["edit", "{}", "--status", "done"], ["edit", "{}", "--status", "done", "--title", "New"]])
def test_done_cannot_skip_the_gate(board, capsys, argv):
    tid = mk(board)
    assert koi(*[a.format(tid) for a in argv]) == 1
    assert f"koi todo done {tid} G1" in capsys.readouterr().err
    t = board.get(tid)
    assert t.status == "approve" and t.title == "Card"
    assert koi("pause", tid) == 0 and koi(*[a.format(tid) for a in argv]) == 1  # a paused ticket keeps its gate


def test_config_ls_and_doctor(board, capsys):
    capsys.readouterr()
    assert koi("get", "config", "--place", "gates") == 0
    out = capsys.readouterr().out
    assert "approve: asks for your OK about design work" in out and "git.auto_merge" in out
    cfg = config.load("p")
    [ok] = gate_doctor.check_gates(cfg)
    assert ok.ok and "design work" in ok.detail
    cfg.proof.mode = "off"
    assert gate_doctor.check_gates(cfg) == [ok]  # the gate does not look at the proof
    cfg.workflow = preset("default")
    assert gate_doctor.check_gates(cfg) == [] and places.gate_lines(cfg.workflow) == []
