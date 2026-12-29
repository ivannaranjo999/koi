"""Tickets, runs and costs that name a role koi no longer has still show (T-553)."""

import pytest

from koi import cli, config as config_mod, projects
from koi.board import Board
from koi.store import Store


@pytest.fixture
def old(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    cfg = config_mod.load("demo")
    board, store = Board.for_config(cfg), Store(cfg.db_path)
    t = board.create("Old work", status="testing", role="tester")
    for role, model in (("tester", "haiku"), ("security", "opus")):
        rid = store.add_run(t.id, role, model, complexity="medium")
        store.update_run(rid, status="finished", outcome="success", cost_usd=0.4, quality=1)
        store.db.execute("UPDATE runs SET quality=1, cost_usd=0.4 WHERE id=?", (rid,))
    store.db.commit()
    store.decision("check", "passed", "full check passed (koi check 3)", t.id, {"n": 3})
    store.decision("merge", "merged", "verify reused from koi check 3, merged into main", t.id,
                   {"verify": "reused", "saved_s": 90.0, "timings": {"push": 1.0}})
    return t.id


@pytest.mark.parametrize("argv, words", [
    (["get", "T-1"], ["Old work"]), (["describe", "T-1"], ["tester", "security"]),
    (["get", "runs"], ["tester", "security"]), (["get", "cost"], ["T-1"]), (["get", "cost", "-a"], ["tester", "security"]),
    (["get", "models", "-a"], ["tester", "security"]), (["describe", "T-1"], ["verify reused from koi check 3"]),
    (["get", "tickets"], ["Old work"]), (["status"], ["T-1"])])
def test_old_records_still_show(old, capsys, argv, words):
    assert old == "T-1" and cli.main(["-p", "demo", *argv]) == 0
    out = capsys.readouterr().out
    assert all(w in out for w in words), out
