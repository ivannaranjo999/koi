"""Agents' human_actions: stored, notified once, shown in status/API, and a blocking one holds back `done`."""

import json
import sys

from koi import cli, human_actions, ops
from koi.board import Board
from koi.engine import Engine
from koi.store import Store
from koi.web import server

from conftest import FakeRunner, git, write_result
from test_engine import FixedBudget, run_until_quiet

ACTIONS = [
    {"what": "Add the API key", "why": "needed to deploy", "how": "edit .env", "blocking": True,
     "setting": {"scope": "project", "name": "x", "key": "k", "value": 1}},
    {"what": "Check the logo", "blocking": False},
    {"what": ""}, "junk", {"why": "no what"},
]


def agent(actions):
    def script(role, spec):
        repo = spec.workdir / "repo"
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "summary": "p"})
        elif role == "programmer":
            (repo / "f.py").write_text("x=1\n")
            git("add", ".", cwd=repo)
            git("commit", "-q", "-m", "f", cwd=repo)
            write_result(spec, {"status": "success", "summary": "b", "human_actions": actions})
        elif role == "reviewer":
            write_result(spec, {"status": "success", "verdict": "approve", "summary": "r"})
        else:
            write_result(spec, {"status": "success", "verdict": "pass", "summary": "t"})
    return script


def make(cfg, actions):
    store = Store(cfg.db_path)
    sent = []
    e = Engine(cfg, runner=FakeRunner(agent(actions)), budget=FixedBudget(),
               notifier=lambda *a, **k: (sent.append((a, k)), store.event(k.get("kind", "notice"), a[0]))[0],
               store=store)
    return e, sent


def merge_branch(e, cfg, tid):
    branch = e.board.get(tid).meta["branch"]
    git("merge", "-q", "--no-ff", "-m", "merge", branch, cwd=cfg.repo)
    e.sync_remote(force=True)


def test_normalize_drops_malformed_and_never_raises():
    out = human_actions.normalize(ACTIONS, "programmer")
    assert [a["what"] for a in out] == ["Add the API key", "Check the logo"]
    assert out[0]["id"] == "A1" and out[0]["blocking"] is True and out[0]["status"] == "open"
    assert out[0]["setting"]["key"] == "k" and out[1]["blocking"] is False and out[1]["role"] == "programmer"
    assert human_actions.normalize("nope") == [] and human_actions.normalize(None) == []


def test_stored_notified_once_and_blocks_done(cfg, monkeypatch):
    e, sent = make(cfg, ACTIONS)
    t = e.board.create("Feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert len(t.human_actions) == 2
    notes = [a for a, k in sent if k.get("kind") == "human_action"]
    assert len(notes) == 2 and "Add the API key" in notes[0][0] and "edit .env" in notes[0][0]
    merge_branch(e, cfg, t.id)
    t = e.board.get(t.id)
    assert t.status == "needs_human" and t.meta["return_to"] == "done"
    assert "blocking human action open" in t.body
    run_until_quiet(e)
    assert len([1 for a, k in sent if k.get("kind") == "human_action"]) == 2  # not notified again
    text = ops.status_text(cfg, e.store, e.board, False)
    assert "Needs you:" in text and f"{t.id} A1 [blocking] Add the API key" in text and "A2 Check the logo" in text
    monkeypatch.setattr(server.config_mod, "projects", lambda: [cfg.name])
    monkeypatch.setattr(server, "load_project", lambda n: cfg)
    assert server.actions_view()["actions"][0]["ticket"] == t.id
    # resolving the non-blocking one is not enough, the blocking one finishes it
    ops.resolve_human_action(e.board, t.id, "a2")
    assert e.board.get(t.id).status == "needs_human"
    ops.resolve_human_action(e.board, t.id, "A1")
    assert e.board.get(t.id).status == "done"
    assert not ops.open_human_actions(e.board)


def test_non_blocking_action_does_not_hold_back_done(cfg):
    e, _ = make(cfg, [{"what": "Look at it"}])
    t = e.board.create("Feature")
    run_until_quiet(e)
    merge_branch(e, cfg, t.id)
    assert e.board.get(t.id).status == "done"
    assert "Look at it" in ops.status_text(cfg, e.store, e.board, False)


def test_old_tickets_load_and_cli_actions(cfg, capsys, monkeypatch):
    board = Board.for_config(cfg)
    t = board.create("Old")
    assert board.get(t.id).human_actions == []
    board.update(t.id, human_actions=human_actions.normalize([{"what": "Do X", "blocking": True}], "tester"))
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    assert cli.main(["actions"]) == 0
    assert "Do X" in capsys.readouterr().out
    assert cli.main(["actions", "resolve", t.id, "A1"]) == 0
    assert cli.main(["actions", "resolve", t.id, "A9"]) == 1
    assert board.get(t.id).human_actions[0]["status"] == "resolved"
