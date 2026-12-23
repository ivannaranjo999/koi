"""SQLite table and methods for the damage of coding runs (T-390); mixed into `Store`."""

from __future__ import annotations

from typing import Any

DAMAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS damage (   -- one row per measured coding run; numbers cover the ticket's whole diff
    run_id INTEGER PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    planned INTEGER NOT NULL,         -- 1 = a plan named files; 0 = outside_lines is not counted
    outside_files INTEGER NOT NULL,
    outside_lines INTEGER NOT NULL,
    outside_removed INTEGER NOT NULL,
    deleted_tests INTEGER NOT NULL,
    unrelated INTEGER NOT NULL,       -- 1 = deleted or rewrote unrelated code without a reason
    sent_back INTEGER NOT NULL,       -- 1 = went back before review for it
    reason TEXT NOT NULL DEFAULT ''   -- the run's removal_reason
);
CREATE INDEX IF NOT EXISTS damage_ticket ON damage (ticket_id, run_id);
"""


class DamageStoreMixin:
    db: Any

    def add_damage(self, run_id: int, ticket_id: str, d: Any, unrelated: bool, sent_back: bool, reason: str) -> None:
        """Keep one `damage.Damage`."""
        from koi.store import utcnow
        self.db.execute("INSERT OR REPLACE INTO damage VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (run_id, ticket_id, utcnow(), int(d.planned), len(d.outside), d.outside_lines,
                         d.outside_removed, d.deleted_tests, int(unrelated), int(sent_back), reason))
        self.db.commit()

    def damage_rows(self) -> list:
        """Every measured run with its model, oldest first."""
        return self.db.execute("SELECT d.*, r.model, r.role FROM damage d JOIN runs r ON r.id = d.run_id"
                               " ORDER BY d.ticket_id, d.run_id").fetchall()
