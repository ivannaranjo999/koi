"""What every Needs you row of the dashboard says besides its own text: what it blocks and what to do."""

from __future__ import annotations

from koi import needs
from koi.need_impact import Impact
from koi.store import Store


class Marks:
    """`add(row)` gives a row `blocks_line` (`needs.impact_line`) and `rank` (0 holds other work, 1 its own ticket,
    2 nothing). One per project. Rows of the pseudo tickets (DEPLOY, DATA, ...) never block; they need no project.
    When the impact cannot be worked out, the rows stay, without the line."""

    def __init__(self, cfg=None, tickets=()) -> None:
        self.unknown = False
        self.found: dict[tuple, needs.Need] = {}
        try:
            found = needs.ticket_items(cfg, Store(cfg.db_path), tickets) if tickets else []
            self.found = {(n.kind, n.ticket, n.id): n for n in found}
        except Exception:
            self.unknown = True

    def add(self, row: dict, kind: str, tid: str = "", item: str = "") -> dict:
        if self.unknown:
            return {**row, "blocks_line": "", "rank": 1}
        n = self.found.get((kind, tid, item)) or needs.Need(kind, tid, item, "", "", impact=Impact(), raw=row)
        return {**row, "blocks_line": needs.impact_line(n), "rank": n.impact.rank}
