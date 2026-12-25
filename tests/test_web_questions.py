"""Planner questions in the dashboard (T-409): GET /api/questions, answering, the ticket view and the card."""
import json
from types import SimpleNamespace

import pytest

from koi import config as config_mod, questions
from koi.board import Board
from koi.web import api_questions, assets
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

EVIL = '<img src=x onerror="alert(1)">'


def ask(board, title, status, *qs, asked="2026-12-22 10:00"):
    t = board.create(title, "## Goal\nx\n")
    board.update(t.id, log="x", status=status, questions=questions.normalize(list(qs), now=asked))
    return t.id


@pytest.fixture
def seeded(web):  # noqa: F811
    """One ticket with a go question, one held by a text and a yes/no question."""
    board = Board.for_config(config_mod.load("webby"))
    go = ask(board, "Export", "planned", {"text": "Which format?", "default": "CSV", "kind": "go"})
    wait = ask(board, "Clean up", "needs_human",
               {"text": EVIL, "default": "30 days", "kind": "wait"},
               {"text": "Delete old data?", "default": "no", "kind": "wait", "yes_no": True})
    return SimpleNamespace(url=web, board=board, go=go, wait=wait)


def rows(s):
    status, text = call(s.url + "/api/questions")
    assert status == 200, text
    return json.loads(text)["questions"]


def answer(s, tid, qid, body, token="tok"):
    status, text = call(f"{s.url}/api/questions/{tid}/{qid}/answer", {"project": "webby", **body}, token=token)
    return status, json.loads(text)


def stored(s, tid):
    return {q["id"]: (q["status"], q["answer"]) for q in s.board.get(tid).meta["questions"]}


def test_lists_open_questions_waiting_ones_first(seeded):
    got = rows(seeded)
    assert [(q["ticket"], q["id"], q["kind"]) for q in got] == [
        (seeded.wait, "Q1", "wait"), (seeded.wait, "Q2", "wait"), (seeded.go, "Q1", "go")]
    first, second, last = got
    assert first["text"] == EVIL and first["default"] == "30 days" and not first["yes_no"] and second["yes_no"]
    assert first["project"] == "webby" and first["title"] == "Clean up"
    assert first["waiting_since"] == "2026-12-22T10:00:00+00:00" and last["waiting_since"] is None


def test_answer_with_text_and_with_the_default(seeded):
    status, d = answer(seeded, seeded.wait, "Q1", {"answer": " 90 days "})
    assert status == 200 and "Q1: 90 days" in d["message"]
    assert [q["id"] for q in rows(seeded)] == ["Q2", "Q1"]
    assert answer(seeded, seeded.wait, "Q2", {"use_default": True})[0] == 200
    assert stored(seeded, seeded.wait) == {"Q1": ("answered", "90 days"), "Q2": ("answered", "no")}
    t = seeded.board.get(seeded.wait)
    assert [q["differs"] for q in t.meta["questions"]] == [True, False]
    assert t.status == "needs_human"  # only the engine moves a ticket


def test_errors_change_nothing(seeded):
    before = seeded.board.get(seeded.wait).text()
    assert answer(seeded, seeded.wait, "Q1", {"answer": "x"}, token="wrong")[0] == 403
    for body in ({}, {"answer": "  "}, {"use_default": False}, {"use_default": "no"}):
        status, d = answer(seeded, seeded.wait, "Q1", body)
        assert status == 400 and "answer is required" in d["error"]
    status, d = answer(seeded, seeded.wait, "Q9", {"answer": "x"})
    assert status == 400 and "no question Q9" in d["error"]
    assert answer(seeded, "T-999", "Q1", {"answer": "x"})[0] == 404
    assert answer(seeded, seeded.wait, "Q1", {"project": "nope", "answer": "x"})[0] == 404
    assert seeded.board.get(seeded.wait).text() == before


def test_an_answered_question_cannot_be_answered_again(seeded):
    assert answer(seeded, seeded.go, "Q1", {"answer": "JSON"})[0] == 200
    status, d = answer(seeded, seeded.go, "Q1", {"answer": "XML"})
    assert status == 400 and "already answered" in d["error"]
    assert stored(seeded, seeded.go) == {"Q1": ("answered", "JSON")}


def test_use_default_needs_a_default(seeded):
    tid = ask(seeded.board, "Plain", "needs_human", "Which color?")
    status, d = answer(seeded, tid, "Q1", {"use_default": True})
    assert status == 400 and "no default" in d["error"] and stored(seeded, tid)["Q1"][0] == "open"


def test_paused_tickets_ask_nothing_and_a_broken_project_hides_no_other(seeded, monkeypatch):
    seeded.board.update(seeded.go, log="x", status="paused")
    monkeypatch.setattr(api_questions.config_mod, "projects", lambda: ["gone", "webby"])
    assert {q["ticket"] for q in rows(seeded)} == {seeded.wait}


def test_ticket_view_and_card_say_since_when_it_waits(seeded):
    detail = json.loads(call(f"{seeded.url}/api/projects/webby/tickets/{seeded.wait}")[1])
    assert [q["id"] for q in detail["questions"]] == ["Q1", "Q2"]
    cards = {t["id"]: t for t in json.loads(call(seeded.url + "/api/projects/webby")[1])["tickets"]}
    assert cards[seeded.wait]["waiting_since"] == detail["waiting_since"] == "2026-12-22T10:00:00+00:00"
    assert cards[seeded.go]["waiting_since"] is None
    seeded.board.update(seeded.wait, log="x", status="backlog")  # sent back by hand: planning again, not waiting
    assert all(q["waiting_since"] is None for q in rows(seeded))


def test_script_draws_text_only_and_is_loaded_before_main():
    js = (assets.JS_DIR / "questions.js").read_text()
    assert "innerHTML =" not in js and "insertAdjacentHTML" not in js
    assert assets.JS_PARTS.index("questions.js") < assets.JS_PARTS.index("main.js")
    page = (assets.STATIC / "index.html").read_text()
    assert page.index('id="questionsList"') < page.index('id="needsList"')
