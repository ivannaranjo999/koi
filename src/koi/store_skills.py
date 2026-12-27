"""SQLite table and methods for the skills each run got (T-534); mixed into `Store`."""

from __future__ import annotations

from typing import Any, Iterable

SKILL_SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_run (
    run_id INTEGER NOT NULL,
    skill TEXT NOT NULL,
    opened INTEGER,           -- 1 = the agent read it, 0 = it did not, NULL = still running or not known
    ts TEXT NOT NULL,
    PRIMARY KEY (run_id, skill)
);
"""


class SkillStoreMixin:
    db: Any

    def add_skill_runs(self, run_id: int, names: Iterable[str]) -> None:
        from koi.store import utcnow
        self.db.executemany("INSERT OR REPLACE INTO skill_run (run_id, skill, ts) VALUES (?,?,?)",
                            [(run_id, n, utcnow()) for n in names])
        self.db.commit()

    def skills_of_run(self, run_id: int) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT skill FROM skill_run WHERE run_id=? ORDER BY skill", (run_id,))]

    def set_skills_opened(self, run_id: int, opened: Iterable[str]) -> None:
        """The run ended: `opened` are the skills it read, the others it got were not read."""
        opened = set(opened)
        self.db.executemany("UPDATE skill_run SET opened=? WHERE run_id=? AND skill=?",
                            [(int(n in opened), run_id, n) for n in self.skills_of_run(run_id)])
        self.db.commit()

    def skill_counts(self, since_iso: str) -> dict[str, tuple[int, int, int]]:
        """skill -> (runs that got it, runs that opened it, runs where that is not known)."""
        q = ("SELECT skill, COUNT(*), COALESCE(SUM(opened), 0), SUM(opened IS NULL) FROM skill_run "
             "WHERE ts >= ? GROUP BY skill")
        return {r[0]: (r[1], r[2], r[3]) for r in self.db.execute(q, (since_iso,))}
