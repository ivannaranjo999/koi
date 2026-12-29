"""The output of `koi get todo`: the items of `koi.needs`, those that hold work first."""
from __future__ import annotations

import sys

from koi import needs, textfmt, times
from koi.commands import gate_todo
from koi.things import output


def show(cfg, items: list[needs.Need], args) -> int:
    """Print the items, one table per kind (`-v`: each in full, `-o`: all as one list)."""
    if args.output:
        output.show(args.output, [n.as_dict() for n in items], ident=lambda n: " ".join(filter(None, (n["ticket"], n["id"]))))
        return 0
    if not items:
        return textfmt.empty("Nothing to do: nothing waits for you.")
    verbose = args.verbose
    parts = [([n for n in items if n.kind == "gate"], lambda rows: gate_todo.show_open(cfg, rows, verbose)),
             ([n for n in items if n.kind in ("hold", "dropped")], lambda rows: _show_holds(rows, verbose)),
             ([n for n in items if n.kind not in ("gate", "hold", "dropped")], lambda rows: _show_actions(rows, verbose))]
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
                              ("Blocks", n.impact.detail), ("To do", needs.todo(n)),
                              ("Command", n.command)]) + "\n")
    else:
        print(textfmt.table(["TICKET", "BLOCKS", "WHY", "COMMAND"],
                            [(n.ticket, n.impact.short, textfmt.plain(n.text), n.command) for n in rows], flex=2))
    print("\nThe whole reason: koi get todo -v, or koi describe TICKET.", file=sys.stderr)


def _show_actions(rows: list[needs.Need], verbose: bool) -> None:
    if verbose:
        for n in rows:
            print(textfmt.kv([("Ticket", n.ticket), ("Action", n.id), ("Blocks", n.impact.detail),
                              ("What", times.localize(n.raw.get("what") or "-")), ("Why", n.raw.get("why")), ("How", n.raw.get("how")),
                              ("To do", needs.todo(n))]) + "\n")
    else:
        print(textfmt.table(["TICKET", "ACTION", "BLOCKS", "WHAT"],
                            [(n.ticket, n.id, n.impact.short, times.localize(n.raw.get("what", ""))) for n in rows], flex=3))
    print("\nDetails: koi get todo -v. Done: koi approve TICKET ACTION. Only take it off the list: koi delete todo TICKET ACTION.", file=sys.stderr)
    if any(n.kind == "rule" for n in rows):  # "Done" would be misleading for these
        print("House rules (RULES): koi approve RULES NAME accepts one, koi delete todo RULES NAME dismisses it.", file=sys.stderr)
