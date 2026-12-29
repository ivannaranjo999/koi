"""Approval gates: their part of `koi get todo`, and `koi describe todo` and `koi approve` for an item `G1`; `koi answer`
(send back) is in `answer_cmd`.
`koi.gates` records the decision; the engine moves the ticket at its next tick."""
from __future__ import annotations

import re
import sys

from koi import cli, gates, paths, proof, textfmt, times
from koi.board import Board, Ticket

_ID = re.compile(r"g\d+", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")  # names of agent-written files must not drive the terminal


def is_gate(item: str | None) -> bool:
    return bool(_ID.fullmatch((item or "").strip()))


def screenshots(cfg, tid: str) -> list[str]:
    """Paths of the images of the newest run that left any, after a line that says when some are missing."""
    dest = paths.proofs_dir(cfg.name) / tid
    files, left_out = proof.latest_pictures(dest)
    return [left_out] * bool(left_out) + [_CONTROL.sub("", str(dest / str(f.get("stored")))) for f in files]


def details(cfg, t: Ticket, g: dict) -> str:
    ok, back = gates.commands(t, g)
    return textfmt.kv([
        ("Ticket", f"{t.id} {t.title}"),
        ("Gate", str(g["id"])),
        ("Status", times.localize(gates.wait_note(t))),
        ("Why again", g.get("changed") or None),
        ("Check", [str(c) for c in g.get("checklist") or []] or "-"),
        ("Branch", t.meta.get("branch") or "-"),
        ("Screenshots", screenshots(cfg, t.id) or "-"),
        ("OK", ok),
        ("Change", back),
    ])


def show_open(cfg, items, verbose: bool) -> None:
    """The gates part of `koi get todo`: the `gate` items of `koi.needs`."""
    if verbose:
        for n in items:
            print(details(cfg, n.obj, n.raw) + "\n" + textfmt.kv([("Blocks", n.impact.detail)]) + "\n")
    else:
        print(textfmt.table(["TICKET", "GATE", "BLOCKS", "WAITS", "BRANCH", "TITLE"],
                            [(t.id, g["id"], n.impact.short, times.local(g.get("asked_at")) or "-", t.meta.get("branch") or "-", t.title)
                             for n in items for t, g in [(n.obj, n.raw)]], flex=5))
    print('\nOK: koi approve TICKET G1. Change: koi answer TICKET "text". '
          "Look: koi describe todo TICKET G1.", file=sys.stderr)


def run(args) -> int:
    """`koi describe todo T-3 G1`, `koi approve T-3 G1`, and why `koi delete todo` does not take a gate off the list."""
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    try:
        t, g = gates.waiting(board, args.id, args.action_id)
        if args.action == "show":
            print(details(cfg, t, g))
        elif args.action == "approve":
            print(gates.approve(board, t.id, g["id"]))
        else:
            raise ValueError("{} is an approval gate: say OK with {}, or send it back with {}".format(g["id"], *gates.commands(t, g)))
        return 0
    except (KeyError, ValueError) as e:  # KeyError: no such ticket; BrokenTicketError keeps its own hint
        if hasattr(e, "hint"):
            raise
        print(f"koi: {e.args[0]}; nothing changed", file=sys.stderr)
        return 1
