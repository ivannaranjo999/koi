"""Approval gates in `koi todo`: the list, `show`, `done` (OK) and `answer` (send back) for an item `G1`.
`koi.gates` records the decision; the engine moves the ticket at its next tick."""
from __future__ import annotations

import re
import sys

from koi import cli, gates, paths, prompt, proof, textfmt, times
from koi.board import Board, Ticket

_ID = re.compile(r"g\d+", re.IGNORECASE)
_VERBS = ("answer", "show", "resolve", "apply")  # `done` arrives as resolve
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")  # names of agent-written files must not drive the terminal


def handles(args) -> bool:
    """True for a verb on an item `G<n>`. `--defaults` belongs to planner questions only, never to a gate."""
    item = (getattr(args, "action_id", None) or "").strip()
    return args.action in _VERBS and bool(_ID.fullmatch(item)) and not getattr(args, "defaults", False)


def screenshots(cfg, tid: str) -> list[str]:
    """Paths of the images of the newest run that left any."""
    dest = paths.proofs_dir(cfg.name) / tid
    for run in proof.index(dest):
        found = [_CONTROL.sub("", str(dest / str(f.get("stored")))) for f in run["files"] if f.get("kind") == "image"]
        if found:
            return found
    return []


def details(cfg, t: Ticket, g: dict) -> str:
    ok, back = gates.commands(t, g)
    return textfmt.kv([
        ("Ticket", f"{t.id} {t.title}"),
        ("Gate", str(g["id"])),
        ("Status", times.localize(gates.wait_note(t))),
        ("Check", [str(c) for c in g.get("checklist") or []] or "-"),
        ("Branch", t.meta.get("branch") or "-"),
        ("Screenshots", screenshots(cfg, t.id) or "-"),
        ("OK", ok),
        ("Change", back),
    ])


def show_open(cfg, board: Board, args) -> bool:
    """The gates part of `koi todo`; False (and nothing printed) when no gate is open."""
    rows = [(t, g) for t in board.tickets() if (g := gates.open_gate(t))]
    if not rows:
        return False
    if getattr(args, "verbose", False):
        for t, g in rows:
            print(details(cfg, t, g) + "\n")
    else:
        print(textfmt.table(["TICKET", "GATE", "WAITS", "BRANCH", "TITLE"],
                            [(t.id, g["id"], times.local(g.get("asked_at")) or "-", t.meta.get("branch") or "-", t.title)
                             for t, g in rows], flex=4))
    print('\nOK: koi todo done TICKET G1. Change: koi todo answer TICKET G1 "text". '
          "Look: koi todo show TICKET G1.", file=sys.stderr)
    return True


def _ask(g: dict, args) -> str:
    if not prompt.interactive(args):
        raise ValueError("missing answer")
    text = prompt.ask(f"{g['id']}: what to change")
    if not text:
        raise ValueError("missing answer")
    return text


def run(args) -> int:
    if not args.id:
        cli._missing(args.cmd, "ticket")
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    try:
        t, g = gates.waiting(board, args.id, args.action_id)
        if args.action == "show":
            print(details(cfg, t, g))
        elif args.action == "resolve":
            print(gates.approve(board, t.id, g["id"]))
        elif args.action == "answer":
            text = " ".join(args.text).strip() or _ask(g, args)
            print(gates.answer(board, t.id, text, g["id"]))
        else:
            raise ValueError(f"{g['id']} is an approval gate: say OK with {gates.commands(t, g)[0]}")
        return 0
    except (KeyError, ValueError) as e:  # KeyError: no such ticket; BrokenTicketError keeps its own hint
        if hasattr(e, "hint"):
            raise
        print(f"koi: {e.args[0]}; nothing changed", file=sys.stderr)
        return 1
