"""What every Needs you row of the dashboard says besides its own text (T-188): what it blocks and what to do."""

from __future__ import annotations

from koi import needs
from koi.need_impact import Impact


class Marks:
    """`add(row)` gives a row `blocks`, `rank` (0 holds other work, 1 its own ticket, 2 nothing) and `todo`.

    One per project. Rows of the pseudo tickets (DEPLOY, DATA, ...) never block; they need no `Marks` of a project."""

    def __init__(self, cfg=None, store=None, tickets=()) -> None:
        found = needs.ticket_items(cfg, store, tickets) if tickets else []
        self.found = {(n.kind, n.ticket, n.id): n for n in found}

    def add(self, row: dict, kind: str, tid: str = "", item: str = "") -> dict:
        n = self.found.get((kind, tid, item)) or needs.Need(kind, tid, item, "", "", impact=Impact())
        return {**row, "blocks": n.impact.text, "rank": n.impact.rank, "todo": needs.todo(n)}
