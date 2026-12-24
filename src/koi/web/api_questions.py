"""Planner questions in the dashboard (T-409): the open ones for Needs you and the ticket view, and answering one.

An answer only writes the ticket's `questions` meta through `koi.answers`; the engine acts on it at its next tick.
"""

from __future__ import annotations

import re
from http import HTTPStatus
from urllib.parse import unquote

from koi import answers, config as config_mod, needs, questions
from koi.board import Board, BrokenTicketError, normalize_id
from koi.store import Store
from koi.web import common
from koi.web.api_needs import Marks
from koi.web.common import ApiError, _iso_local, _text


def waiting_since(t) -> str | None:
    """Since when the ticket is held for the human's answer; None when work is not waiting for one."""
    return _iso_local(questions.waiting_since(t)) if t.status == "needs_human" else None


def question_rows(project: str, t) -> list[dict]:
    """The ticket's open questions, those that hold it first."""
    since = waiting_since(t)
    rows = [{"project": project, "ticket": t.id, "title": t.title, "id": str(q["id"]), "text": str(q.get("text") or ""),
             "default": str(q.get("default") or ""), "kind": q.get("kind"), "yes_no": bool(q.get("yes_no")),
             "asked": _iso_local(str(q.get("asked") or "")), "waiting_since": since if q.get("kind") == "wait" else None}
            for q in questions.open_questions(t)]
    return sorted(rows, key=_waits_first)


def _waits_first(row: dict) -> bool:
    return row["waiting_since"] is None


def questions_view() -> dict:
    """Open questions across all projects, those that hold other work or their ticket first (then projects and tickets in order)."""
    out = []
    for name in config_mod.projects():
        try:
            cfg = common.load_project(name)
            tickets = Board.for_config(cfg).tickets()
            marks = Marks(cfg, Store(cfg.db_path), tickets)
        except Exception:
            continue  # an unreadable project must not hide the questions of the others
        for t in tickets:
            if needs.open_questions(t):
                out += [marks.add(r, "question", t.id, r["id"]) for r in question_rows(name, t)]
    return {"questions": sorted(out, key=lambda r: (r["rank"], _waits_first(r)))}


def answer_action(method: str, path: str, body: dict) -> dict:
    """POST /api/questions/<ticket>/<qid>/answer {project, answer} or {project, use_default: true}."""
    m = re.fullmatch(r"/api/questions/([^/]+)/([^/]+)/answer", path)
    if not m or method != "POST":
        raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")
    tid, qid = normalize_id(unquote(m.group(1))), unquote(m.group(2))
    board = Board.for_config(common.load_project(_text(body, "project")))
    try:
        t = board.get(tid)
    except BrokenTicketError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    except KeyError:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    text = None
    if body.get("use_default") is not True:
        text = _text(body, "answer")
    elif any(str(q["id"]).casefold() == qid.strip().casefold() and not q.get("default")
             for q in questions.open_questions(t)):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{qid} has no default answer; write one")
    try:
        return {"ok": True, "message": answers.answer_question(board, tid, qid, text)}
    except KeyError:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{tid} has no question {qid}")
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
