"""The output of `koi todo` without a verb: the items of `koi.needs`, those that hold work first."""
from __future__ import annotations

import json
import sys

from koi import needs, textfmt, times
from koi.commands import answers_cmd, gate_todo


def show(cfg, items: list[needs.Need], args) -> int:
    """Print the items, one table per kind (`-v`: each in full, `--json`: all as one list)."""
    if getattr(args, "json", False):
        print(json.dumps([n.as_dict() for n in items], indent=2, ensure_ascii=False))
        return 0
    if not items:
        return textfmt.empty("Nothing to do: nothing waits for you.")
    verbose = getattr(args, "verbose", False)
    parts = [([n for n in items if n.kind == "gate"], lambda rows: gate_todo.show_open(cfg, rows, verbose)),
             ([n for n in items if n.kind == "hold"], lambda rows: _show_holds(rows, verbose)),
             ([n for n in items if n.kind not in ("gate", "hold", "question")], lambda rows: _show_actions(rows, verbose)),
             ([n for n in items if n.kind == "question"], lambda rows: answers_cmd.show_open(rows, verbose))]
    first = True
    for rows, show in parts:
        if not rows:
            continue
        if not first and not verbose:  # verbose items already end with an empty line
            print()
        show(rows)
        first = False
    return 0


def _show_holds(rows: list[needs.Need], verbose: bool) -> None:
    """Tickets handed to the person: why, and the command that lets them go on."""
    if verbose:
        for n in rows:
            print(textfmt.kv([("Ticket", f"{n.ticket} {n.title}"), ("Since", n.since or "-"),
                              ("Why", [textfmt.plain(x) for x in times.localize(n.raw["reason"]).splitlines()]),
                              ("Blocks", n.impact.text.removeprefix("blocks ")), ("To do", needs.todo(n)),
                              ("Command", n.command)]) + "\n")
    else:
        print(textfmt.table(["TICKET", "BLOCKS", "WHY", "COMMAND"],
                            [(n.ticket, n.impact.short, textfmt.plain(n.text), n.command) for n in rows], flex=2))
    print("\nThe whole reason: koi todo -v, or koi show TICKET.", file=sys.stderr)


def _show_actions(rows: list[needs.Need], verbose: bool) -> None:
    if verbose:
        for n in rows:
            print(textfmt.kv([("Ticket", n.ticket), ("Action", n.id), ("Blocks", n.impact.text.removeprefix("blocks ")),
                              ("What", n.raw.get("what") or "-"), ("Why", n.raw.get("why")), ("How", n.raw.get("how")),
                              ("To do", needs.todo(n))]) + "\n")
    else:
        print(textfmt.table(["TICKET", "ACTION", "BLOCKS", "WHAT"],
                            [(n.ticket, n.id, n.impact.short, n.raw.get("what", "")) for n in rows], flex=3))
    print("\nDetails: koi todo -v. Done: koi todo done TICKET ACTION.", file=sys.stderr)
    if any(n.kind == "rule" for n in rows):  # "done" would be misleading for these
        print("House rules (RULES): koi todo apply RULES NAME accepts one, koi todo done RULES NAME dismisses it.", file=sys.stderr)
