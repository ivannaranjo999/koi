"""SQLite table and methods for what each run read from the brain and from the code; mixed into `Store`."""

from __future__ import annotations

import json
from typing import Any

BRAIN_SCHEMA = """
CREATE TABLE IF NOT EXISTS brain_run (
    run_id INTEGER PRIMARY KEY,
    brain_tokens INTEGER NOT NULL,  -- estimates: characters / 4
    code_tokens INTEGER NOT NULL,
    notes TEXT NOT NULL             -- JSON list of the notes opened
);
"""


class BrainStoreMixin:
    db: Any

    def add_brain_run(self, run_id: int, brain_tokens: int, code_tokens: int, notes: list[str]) -> None:
        self.db.execute("INSERT OR REPLACE INTO brain_run (run_id, brain_tokens, code_tokens, notes) VALUES (?,?,?,?)",
                        (run_id, brain_tokens, code_tokens, json.dumps(notes)))
        self.db.commit()

    def brain_runs_since(self, since_iso: str) -> list[dict[str, Any]]:
        """Recorded runs started since then, each with its role and start."""
        q = ("SELECT b.*, r.role, r.started_at FROM brain_run b JOIN runs r ON r.id = b.run_id "
             "WHERE r.started_at >= ? ORDER BY b.run_id")
        return [{**dict(r), "notes": json.loads(r["notes"])} for r in self.db.execute(q, (since_iso,))]
