"""`koi set ticket T-3 KEY=VALUE ...`: priority, kind, title, status, what a ticket waits for, a note, and with
`--from` a new description, in one command. Every pair is checked before the first change, so a refused command changes nothing."""
from __future__ import annotations

import sys

from koi import cli, drop_ops, dropped, gates, ops, prompt, ticket_text
from koi.board import KINDS, Board, Ticket
from koi.commands import drop_cmd, from_file, pairs, tickets

# key: what it takes, for the help and the usage errors
KEYS = {"priority": "1 (most urgent) to 5, only while the ticket is backlog or planned", "kind": ", ".join(KINDS),
        "title": "the new title", "status": "move it to this status; backlog also puts a dropped ticket back",
        "without": "T-1,T-2: no longer wait for these tickets, e.g. one that was dropped",
        "note": "a note in the log of an open ticket, for the next agent run; changes nothing else"}
STATUS_HELP = {
    "backlog": "an idea (the builder picks it up)",
    "planned": "plan ready, waiting for the builder",
    "in_progress": "the builder or uiux is working, or rework after review or tests",
    "review": "waiting for the reviewer",
    "testing": "waiting for the test step of your own workflow",
    "ready_to_merge": "reviewed and tested; you merge the branch",
    "split": "split into children; becomes done when they all are (set by koi)",
    "done": "finished",
    "needs_human": 'an agent needs your answer (`koi describe T-3`, then `koi answer T-3 "your answer"`)',
    "paused": "set aside until `koi resume T-3` puts it back",
    "dropped": "will not be done: `koi delete T-3` does this, `koi set T-3 status=backlog` takes it back",
}


def _usage(message: str) -> None:
    cli._SUBS["set ticket"].error(message)


def _pairs(words: list[str]) -> dict[str, str]:
    """KEY=VALUE words as a dict; a usage error for a wrong key or a value it cannot have."""
    out = pairs.parse(words, KEYS, _usage)
    if "priority" in out and out["priority"] not in map(str, ops.PRIORITIES):
        _usage("priority takes a number from 1 (most urgent) to 5")
    if "kind" in out and out["kind"] not in KINDS:
        _usage(f"invalid kind: {out['kind']!r} (one of {', '.join(KINDS)})")
    return out


def _check_status(cfg, board: Board, status: str) -> None:
    if status in board.statuses:
        return
    titles = {s.id: s.title for s in cfg.workflow.stages}
    legend = "\n".join(f"  {s:<14} {titles.get(s) or STATUS_HELP.get(s, '')}".rstrip() for s in board.statuses)
    _usage(f"invalid status: {status!r}\nstatus is one of:\n{legend}")


def _refusal(t: Ticket, new: dict[str, str]) -> str:
    """Why these changes are not made; "" when they can be."""
    if new.get("status") == dropped.DROPPED:
        return f"{t.id} is dropped already" if t.status == dropped.DROPPED else f'to drop {t.id}: koi delete {t.id} -r "why"'
    if why := dropped.leave_refusal(t):  # only `status=backlog` alone takes it back, see `set_ticket`
        return why
    if "priority" in new and t.status not in ("backlog", "planned"):
        return f"{t.id} is {t.status}: priority can only change while a ticket is backlog or planned"
    return gates.skip_refusal(t) if new.get("status") == "done" else ""


def _ask_status(board: Board, t: Ticket) -> str:
    opts = list(board.statuses)
    return opts[prompt.choose(f"Move {t.id} to which status?", opts, default=opts.index(t.status) if t.status in opts else None)]


def set_ticket(args) -> int:
    words = list(args.pairs)
    if args.id and "=" in args.id:  # `koi set ticket status=done`: the ticket is asked for
        words, args.id = [args.id, *words], None
    new = _pairs(words)
    source = args.from_file
    if not new and source is None and not prompt.interactive(args):
        _usage("say what to change: " + ", ".join(f"{k}=..." for k in KEYS) + ", or --from FILE for the text")
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    tid = cli._pick_ticket(args, board, "set ticket")
    if tid is None:
        return 1
    t = board.get(tid)
    if not new and source is None:
        new = {"status": _ask_status(board, t)}
        if new["status"] == dropped.DROPPED:  # chosen in the list: asks for the reason and about its parts
            args.id = t.id
            return drop_cmd.delete_ticket(args)
    if "status" in new:
        _check_status(cfg, board, new["status"])
    try:
        if t.status == dropped.DROPPED and new == {"status": "backlog"} and source is None:
            print(drop_ops.undrop(store, board, t.id))
            return 0
        if why := _refusal(t, new):
            raise ValueError(why)
        without = drop_ops.check_without(board, t.id, [i for i in new.get("without", "").split(",") if i.strip()])
        if "note" in new and (why := ticket_text.note_refusal(t)):
            raise ValueError(why)
        if source is not None:  # first: it checks the text itself, and a refusal must change nothing
            print(ticket_text.replace(store, board, t.id, from_file.read_text(source)))
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    _change(cfg, store, board, t.id, new, without)
    return 0


def _change(cfg, store, board: Board, tid: str, new: dict[str, str], without: list[str]) -> None:
    if note := new.get("note"):  # before a status change: a ticket that gets done still takes it
        print(ticket_text.add_note(store, board, tid, note))
    if title := new.get("title"):
        board.update(tid, title=title, log=f"human: title -> {title}")
        print(f"{tid} title: {title}")
    if "priority" in new:
        print(ops.set_priority(board, tid, int(new["priority"])))
    if "kind" in new:
        print(ops.set_kind(board, tid, new["kind"]))
    for other in without:
        print(drop_ops.without(board, tid, other))
    if status := new.get("status"):
        done = status == "done"
        print((ops.mark_done(cfg, store, board, tid, "marked done") if done
               else ops.set_status(board, tid, status, f"moved to {status}")) + tickets._stops(cfg, board, tid))
