"""`koi drop` and `koi undrop`: say that a ticket will not be done, and take it back (T-201)."""
from __future__ import annotations

import sys

from koi import cli, drop_ops, dropped, prompt
from koi.board import normalize_id


def _fail(why) -> int:
    print(f"koi: {why}", file=sys.stderr)
    return 1


def cmd_drop(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    tid = cli._pick_ticket(args, board, "drop", skip=("done", dropped.DROPPED))
    if tid is None:
        return 1
    t = board.get(tid)
    if why := dropped.refusal(t):
        return _fail(why)
    asks = prompt.interactive(args)
    reason, parts = getattr(args, "reason", None), getattr(args, "parts", None)
    if not (reason or "").strip():
        if not asks:
            cli._missing("drop", "--reason")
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
    print(msg + next((s for i in ids if (s := cli._stops(cfg, board, i))), ""))
    return 0


def cmd_undrop(args) -> int:
    store, board = cli._stores(cli._cfg(args))
    if not args.id and not any(t.status == dropped.DROPPED for t in board.tickets()):
        print("no dropped tickets")
        return 1
    tid = cli._pick_ticket(args, board, "undrop", skip=[s for s in board.statuses if s != dropped.DROPPED])
    if tid is None:
        return 1
    try:
        print(drop_ops.undrop(store, board, tid))
    except ValueError as e:
        return _fail(e)
    return 0


def without(board, tid: str, others: str) -> int:
    """`koi edit T-5 --without T-3`."""
    for other in [i for i in others.split(",") if i.strip()]:
        try:
            print(drop_ops.without(board, tid, normalize_id(other)))
        except ValueError as e:
            return _fail(e)
    return 0
