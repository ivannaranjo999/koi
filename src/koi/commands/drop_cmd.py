"""`koi delete ticket`: say that a ticket will not be done. `koi set T-3 status=backlog` takes it back (`ticket_set`)."""
from __future__ import annotations

import sys

from koi import cli, drop_ops, dropped, prompt
from koi.commands import tickets
from koi.board import CLOSED


def _fail(why) -> int:
    print(f"koi: {why}", file=sys.stderr)
    return 1


def delete_ticket(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    tid = cli._pick_ticket(args, board, "delete ticket", skip=CLOSED)
    if tid is None:
        return 1
    t = board.get(tid)
    if why := dropped.refusal(t):
        return _fail(why)
    reason, parts = getattr(args, "reason", None), getattr(args, "parts", None)  # absent when `koi set ticket` asked
    if getattr(args, "dry_run", False):
        print(drop_ops.preview(board, t.id, parts))
        return 0
    asks = prompt.interactive(args)
    if not (reason or "").strip():
        if not asks:
            cli._missing("delete ticket", "--reason")
        reason = prompt.ask(f"Why will {t.id} “{t.title}” not be done?")
        if not reason:
            return _fail("nothing changed: a reason is needed")
    kids = dropped.open_parts(t, board.tickets())
    if kids and parts is None:
        names = ", ".join(k.id for k in kids)
        if not asks:
            return _fail(f"{t.id} has open parts ({names}): add --parts to drop them too, or --no-parts to keep them")
        parts = prompt.confirm(f"Drop its open parts too ({names})?", True)
    try:
        msg, ids = drop_ops.drop(store, board, t.id, reason, bool(parts))
    except ValueError as e:
        return _fail(e)
    print(msg + next((s for i in ids if (s := tickets._stops(cfg, board, i))), ""))
    return 0
