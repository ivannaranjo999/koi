"""Record answers to planner questions on the board: the one I/O wrapper the CLI and web use (T-406).

Only the `questions` meta and the ticket log change. Ticket status is the engine's job.
"""

from __future__ import annotations

from koi import questions
from koi.board import Board, Ticket


def _save(board: Board, t: Ticket, new: list[dict], ids: list[str]) -> str:
    message = "answered " + "; ".join(f"{q['id']}: {q['answer'] or '(no answer)'}" for q in new if q["id"] in ids)
    board.update(t.id, log=message, questions=new)
    return f"{t.id}: {message}"


def answer_question(board: Board, tid: str, qid: str, text: str | None = None) -> str:
    """Answer one question (no text: its default). KeyError: no such question; ValueError: already answered."""
    t = board.get(tid)
    new = questions.answer(questions.questions(t), qid, text)
    ids = [q["id"] for q in new if str(q["id"]).casefold() == qid.strip().casefold()]
    return _save(board, t, new, ids)


def answer_all_defaults(board: Board, tid: str) -> str:
    """Answer every open question with its default."""
    t = board.get(tid)
    ids = [q["id"] for q in questions.open_questions(t)]
    if not ids:
        return f"{t.id}: no open questions"
    return _save(board, t, questions.answer_defaults(questions.questions(t)), ids)
