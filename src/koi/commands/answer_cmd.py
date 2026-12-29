"""`koi answer T-3 "..."`: what a person says to a ticket that waits for them. An open approval gate goes back to the agent with
the text; a ticket held in Needs you goes on with it as a note, as `koi retry --note` does."""
from __future__ import annotations

import sys

from koi import cli, gates, needs, ops, prompt
from koi.board import Board


def _fail(why: str) -> int:
    print(f"koi: {why}; nothing changed", file=sys.stderr)
    return 1


def cmd_answer(args) -> int:
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    t = board.get(args.id)
    gate = gates.open_gate(t)
    if gate is None:
        if t.status != needs.NEEDS_HUMAN:
            return _fail(f"{t.id} does not wait for an answer")
        if t.meta.get("return_to") == "done":  # merged: with a note an agent would work on it again
            [first, *_] = needs.ticket_items(cfg, cli._stores(cfg)[0], [t])
            return _fail(f"{t.id} is merged and does not wait for an answer; it is done with: {first.command}")
    text = " ".join(args.text).strip()
    if not text and prompt.interactive(args):
        text = prompt.ask(f"{gate['id']}: what to change" if gate else f"Your answer for {t.id}").strip()
    if not text:
        return _fail("missing answer")
    try:
        print(gates.answer(board, t.id, text, gate["id"]) if gate else ops.retry(board, t.id, text, workflow=cfg.workflow))
    except ValueError as e:
        return _fail(str(e))
    return 0
