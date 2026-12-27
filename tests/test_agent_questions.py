"""Questions only a person can answer (T-554): from the agent to Needs you, Telegram and the dashboard, and back as a
note. Tickets of an older koi may still carry planner questions (`questions:`): they load, show, and wait for nothing."""
import json

import pytest

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from koi import cli, config, needs, ops
from koi.board import Board
from koi.store import Store
from koi.views.notes import with_waits
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)
from workflows import old_roles

OLD = [{"id": "Q1", "text": "Delete the old data?", "default": "no", "kind": "wait", "yes_no": True, "status": "open",
        "answer": "", "answered_at": "", "asked": "2026-12-01 10:00", "differs": False, "handled": False, "role": "planner"},
       {"id": "Q2", "text": "Colour?", "default": "blue", "kind": "go", "status": "answered", "answer": "red",
        "differs": True, "handled": False}]
OLD_TEXT = "## Goal\nx\n\n## Assumptions\n- Q2 (assumed): Colour? -> blue\n\n## Decisions\n- Where? -> here (found)\n"


def _asks_once(asker, seen):
    def agent(role, spec):
        text = (spec.workdir / "ctx" / "ticket.md").read_text()
        if role == asker and "human note:" not in text:
            write_result(spec, {"status": "needs_human", "human_only": True, "questions": ["Spend $500?"]})
        else:
            seen.append((role, "human note: yes, buy it" in text))
            happy_agent(role, spec)
    return agent


@pytest.mark.parametrize("asker", ["builder", "planner"])
def test_a_question_holds_the_ticket_until_the_answer(cfg, asker):
    if asker == "planner":
        cfg.workflow = old_roles()
    seen, pushed = [], []
    e = make_engine(cfg, _asks_once(asker, seen))
    log = e.notify

    def notify(msg, tid=None, kind="notice", push=True, short=""):
        pushed.extend([(msg, short)] if push and kind == "needs_human" else [])
        log(msg, tid)
    e.notify = notify
    t = e.board.create("Expensive")
    run_until_quiet(e, 6)
    [n] = needs.items(cfg, e.store, e.board.tickets())
    command = f'koi retry {t.id} --note "your answer"'
    assert (n.kind, n.text, n.command, n.waits) == ("hold", f"{asker} has questions: Spend $500?", command, True)
    [(msg, short)] = pushed  # the Telegram message
    assert "Spend $500?" in msg and command in msg and "Spend $500?" in short
    assert f"/retry {t.id} your answer" in ops.status_text(cfg, e.store, e.board, True)
    ops.retry(e.board, t.id, note="yes, buy it", workflow=cfg.workflow)
    assert needs.items(cfg, e.store, e.board.tickets()) == []
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge" and seen[0] == (asker, True)


def test_the_dashboard_and_ls_show_since_when_it_waits(web, capsys):  # noqa: F811
    board = Board.for_config(config.load("webby"))
    asks = board.create("Asks", status="needs_human").id
    board.update(asks, log="needs human: builder has questions: Spend $500?")
    stuck = board.create("Stuck", status="needs_human").id
    board.update(stuck, log="needs human: builder failed 3 times; last: exit 1")
    get = lambda path: json.loads(call(web + path)[1])  # noqa: E731
    cards = {t["id"]: t["waiting_since"] for t in get("/api/projects/webby")["tickets"]}
    assert cards[asks] and cards[stuck] is None
    row = next(h for h in get("/api/gates")["holds"] if h["ticket"] == asks)
    assert row["answer"] and row["questions"] == ["Spend $500?"]
    assert get(f"/api/projects/webby/tickets/{asks}")["blocked"]["questions"] == ["Spend $500?"]
    assert call(web + "/api/questions")[0] == 404
    capsys.readouterr()
    assert cli.main(["-p", "webby", "ls", "--json"]) == 0
    notes = {t["id"]: t["note"] for t in json.loads(capsys.readouterr().out)}
    assert notes[asks] == f"waits for your answer since {needs.answer_since(board.get(asks))}"
    assert "waits for your answer" not in notes[stuck]
    assert with_waits({asks: "running: builder"}, [board.get(asks)]) == {asks: "running: builder"}


def test_an_old_ticket_with_open_questions_does_not_wait(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Old", OLD_TEXT, status="planned", role="programmer", questions=OLD)
    assert needs.items(cfg, e.store, e.board.tickets()) == []
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge" and t.meta["questions"] == OLD
    assert "## Assumptions" in t.body and "## Decisions" in t.body


def test_old_tickets_and_settings_still_load_and_show(web, capsys):  # noqa: F811
    cfg = config.load("webby")
    path = cfg.dir.parent.parent / "config" / "projects" / "webby.yaml"
    assert path.exists(), path
    path.write_text(path.read_text() + "\nplanner:\n  questions: never_wait\n")
    board, store = Board.for_config(config.load("webby")), Store(cfg.db_path)
    tid = board.create("Old", OLD_TEXT, status="planned", questions=OLD).id
    store.decision("questions", "wait", "Delete the old data?", tid)
    for argv, want in ((["show", tid, "--full"], "## Assumptions"), (["show", tid], "Old"), (["why", tid], ""),
                       (["cost", "--overhead"], "Parallel overlap"), (["todo", "--json"], "[]"), (["actions"], "")):
        capsys.readouterr()
        assert cli.main(["-p", "webby", *argv]) == 0, argv
        assert want.strip("# ") in capsys.readouterr().out, argv
