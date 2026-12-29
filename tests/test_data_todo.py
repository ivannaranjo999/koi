"""`koi get todo` with DATA rows: list, show, apply, done."""
import sys

import pytest

from koi import cli, config, data_requests as dr
from koi.board import Board
from koi.datadetect import Candidate
from koi.store import Store


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    for name in ("data", "uploads", "extra"):
        (repo / name).mkdir()
        (repo / name / "f").write_text("1")
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local"]) == 0
    cfg = config.load("p")
    store = Store(cfg.db_path)
    dr.save_proposal(cfg, store, [Candidate("data", "folder", 2048, "app.py:3"), Candidate("uploads", "folder", 1, "x")])
    dr.add_requests(cfg, store, "T-9", "tester", dr.measure(cfg.repo, [{"path": "extra", "why": "samples"}]), "2026-12-23")
    return cfg


def koi(*argv):
    return cli.main(["-p", "p", *argv])


def mounts():
    return config.load("p").runner.mounts


def test_list_after_ticket_rows(proj, capsys):
    b = Board.for_config(proj)
    t = b.create("Job")
    b.update(t.id, human_actions=[{"id": "A1", "what": "Flip a switch", "why": "it is off", "status": "open"}])
    capsys.readouterr()
    assert koi("get", "todo") == 0
    rows = [line.split()[:2] for line in capsys.readouterr().out.splitlines()[1:]]
    assert rows == [[t.id, "A1"], ["DATA", "A1"], ["DATA", "R1"]]
    assert koi("get", "todo", "-v") == 0 and "T-9 tester: samples" in capsys.readouterr().out
    assert koi("describe", "todo", t.id, "a1") == 0 and "it is off" in capsys.readouterr().out


def test_show_lists_numbered_paths(proj, capsys):
    assert koi("describe", "todo", "data", "a1") == 0
    out = capsys.readouterr().out
    assert "app.py:3" in out and "2 KB" in out and "1  data" in out and "2  uploads" in out


def test_apply_all(proj):
    assert koi("todo", "apply", "DATA", "A1", "--yes") == 0
    assert mounts() == ["data", "uploads"]
    assert koi("todo", "apply", "DATA", "A1", "--yes") == 1  # answered


@pytest.mark.parametrize("only, want", [("2", ["uploads"]), ("1,2", ["data", "uploads"]), ("none", [])])
def test_apply_only(proj, only, want):
    assert koi("todo", "apply", "DATA", "A1", "--only", only, "-y") == 0
    assert mounts() == want


@pytest.mark.parametrize("only", ["3", "0", "x", ""])
def test_bad_only_changes_nothing(proj, only, capsys):
    assert koi("todo", "apply", "DATA", "A1", "--only", only, "-y") == 1
    assert "--only takes numbers" in capsys.readouterr().err and mounts() is None


def test_apply_asks_first(proj, monkeypatch):
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: False)
    assert koi("todo", "apply", "DATA", "R1") == 1 and mounts() is None
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: True)
    assert koi("todo", "apply", "DATA", "R1") == 0 and mounts() == ["extra"]


def test_done_skips(proj, capsys):
    assert koi("todo", "done", "DATA", "A1") == 0 and koi("todo", "done", "DATA", "R1") == 0
    capsys.readouterr()
    assert koi("get", "todo") == 0 and "Nothing to do" in capsys.readouterr().err
    assert mounts() is None


def test_unknown_item_and_missing_ids(proj, capsys):
    assert koi("todo", "done", "DATA", "R7") == 1 and "R7" in capsys.readouterr().err
    assert koi("describe", "todo", "T-404", "A1") == 1
    with pytest.raises(SystemExit):
        koi("describe", "todo")
