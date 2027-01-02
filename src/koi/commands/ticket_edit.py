"""`koi edit ticket T-3`: the description in the person's editor (`koi.ticket_text` has the rules)."""
from __future__ import annotations

import sys

from koi import cli, ticket_text
from koi.commands import editor


def edit_ticket(args) -> int:
    store, board = cli._stores(cli._cfg(args))
    tid = cli._pick_ticket(args, board, "edit ticket")
    if tid is None:
        return 1
    t = board.get(tid)
    if why := ticket_text.replace_refusal(store, board, t):  # before the person types anything
        print(f"koi: {why}", file=sys.stderr)
        return 1

    def save(text: str) -> int:
        print(ticket_text.replace(store, board, t.id, text))
        return 0

    return editor.edit_text(args, f"{t.id}.md", ticket_text.description(t) + "\n", save)
