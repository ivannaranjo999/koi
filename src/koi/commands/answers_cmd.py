"""Planner questions in the terminal: `koi todo answer`, the questions under `koi todo`, and the "waits for your
answer" note of `koi ls` and `koi status`. Only records answers; the engine acts on them and changes the status."""
from __future__ import annotations

import sys

from koi import answers, cli, gates, prompt, questions, textfmt, times
from koi.board import Board

_YES_NO = {"y": "yes", "yes": "yes", "n": "no", "no": "no"}


def handles(args) -> bool:
    """True for `koi todo answer`. An answer's extras with another verb are a usage error, not silently dropped."""
    if args.action == "answer":
        return True
    if getattr(args, "text", None) or getattr(args, "defaults", False):
        what = "--defaults" if getattr(args, "defaults", False) else " ".join(args.text)
        cli._SUBS[args.cmd].error(f"unrecognized arguments: {what} (only for `koi todo answer`)")
    return False


# ---------------------------------------------------------------- waiting
def wait_note(t) -> str:
    """`waits for your answer since <time>` while the ticket is held for an answer, else ''."""
    since = questions.waiting_since(t) if t.status == "needs_human" else None
    # `asked` is already the host's local time (board.now_str), so it is printed as it is
    return f"waits for your answer since {since}" if since else ""


def with_waits(notes: dict[str, str], tickets) -> dict[str, str]:
    """`notes` (ticket id -> note) where a ticket held for an answer or an OK says so, unless an agent runs on it."""
    waits = {t.id: note for t in tickets if (note := wait_note(t) or times.localize(gates.wait_note(t)))}
    return {**notes, **{i: w for i, w in waits.items() if not notes.get(i, "").startswith("running")}}


# ---------------------------------------------------------------- list
def _kind(q: dict) -> str:
    return "waits" if q.get("kind") == "wait" else "goes on"


def show_open(items, verbose: bool) -> None:
    """The questions part of `koi todo`: the `question` items of `koi.needs`, those that wait first."""
    rows = sorted(((n.obj, n.raw, n.impact) for n in items), key=lambda r: (r[2].rank, r[1].get("kind") != "wait"))
    if verbose:
        for t, q, impact in rows:
            print(textfmt.kv([("Ticket", t.id), ("Question", f"{q['id']} ({_kind(q)})"), ("Text", q.get("text") or "-"),
                              ("Default", q.get("default") or "-"),
                              ("Blocks", impact.text.removeprefix("blocks ")),
                              ("Status", (q.get("kind") == "wait" and wait_note(t)) or f"asked {q.get('asked') or '-'}")])
                  + "\n")
    else:
        print(textfmt.table(["TICKET", "Q", "KIND", "BLOCKS", "QUESTION", "DEFAULT"],
                            [(t.id, q["id"], _kind(q), impact.short, q.get("text", ""), textfmt.clip(q.get("default") or "-", 40))
                             for t, q, impact in rows], flex=4, right=[]))
    print('\nAnswer: koi todo answer TICKET Q1 "text", or koi todo answer TICKET --defaults.', file=sys.stderr)


# ---------------------------------------------------------------- answer
def _checked(q: dict, text: str) -> str | None:
    """The answer to store; None when a yes/no question got something else (its own default is always fine)."""
    if not q.get("yes_no") or text.casefold() == str(q.get("default") or "").casefold():
        return text
    return _YES_NO.get(text.casefold())


def _ask(q: dict) -> str:
    label = f"{q['id']}: {q.get('text')}" + (" (yes/no)" if q.get("yes_no") else "")
    while True:
        text = prompt.ask(label, str(q.get("default") or ""))
        if not text:
            raise ValueError("missing answer")
        value = _checked(q, text)
        if value is not None:
            return value
        print("  please answer yes or no")


def _answer_one(board: Board, args) -> str:
    t = board.get(args.id)
    q = next((q for q in questions.questions(t) if str(q["id"]).casefold() == args.action_id.strip().casefold()), None)
    if q is None:
        raise ValueError(f"no question {args.action_id!r} on {t.id}")
    if q.get("status") == "answered":
        raise ValueError(f"{q['id']} on {t.id} is already answered")
    text = " ".join(" ".join(args.text).split())
    if not text:
        if not prompt.interactive(args):
            raise ValueError("missing answer")
        value = _ask(q)
    elif (value := _checked(q, text)) is None:
        raise ValueError(f"{q['id']} is a yes/no question: answer yes or no")
    return answers.answer_question(board, t.id, q["id"], value)


def _answer_defaults(board: Board, tid: str) -> str:
    t = board.get(tid)
    todo = questions.open_questions(t)
    if not todo:
        raise ValueError(f"{t.id} has no open questions")
    bare = [str(q["id"]) for q in todo if not q.get("default")]
    if bare:  # an empty answer would release the ticket without telling the planner anything
        raise ValueError(f"no default for {', '.join(bare)} on {t.id}: answer it with text first")
    return answers.answer_all_defaults(board, t.id)


def run(args) -> int:
    if not args.id or not (args.action_id or args.defaults):
        cli._missing(args.cmd, "ticket, question id (or --defaults)")
    if args.defaults and args.action_id:
        cli._SUBS[args.cmd].error("--defaults answers every open question: leave out the question id")
    board = Board.for_config(cli._cfg(args))
    try:
        print(_answer_defaults(board, args.id) if args.defaults else _answer_one(board, args))
        return 0
    except (KeyError, ValueError) as e:  # KeyError: no such ticket; BrokenTicketError keeps its own hint
        if hasattr(e, "hint"):
            raise
        print(f"koi: {e.args[0]}; nothing changed", file=sys.stderr)
        return 1
