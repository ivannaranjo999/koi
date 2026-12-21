"""SQLite tables and methods for per-run MCP usage (T-372); mixed into `Store`."""

from __future__ import annotations

from typing import Any, Iterable

MCP_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_run (
    run_id INTEGER NOT NULL,
    ticket_id TEXT,
    stage TEXT,
    server TEXT NOT NULL,
    schema_tokens INTEGER DEFAULT 0,
    turns INTEGER DEFAULT 0,
    ts TEXT NOT NULL,
    PRIMARY KEY (run_id, server)
);
CREATE TABLE IF NOT EXISTS mcp_calls (
    run_id INTEGER NOT NULL,
    server TEXT NOT NULL,
    tool TEXT NOT NULL,
    calls INTEGER DEFAULT 0,
    errors INTEGER DEFAULT 0,
    result_tokens INTEGER DEFAULT 0,
    duration_ms INTEGER,
    PRIMARY KEY (run_id, server, tool)
);
"""


class McpStoreMixin:
    db: Any

    def add_mcp_run(self, run_id: int, ticket_id: str, stage: str, server: str, schema_tokens: int = 0) -> None:
        from koi.store import utcnow
        self.db.execute("INSERT OR REPLACE INTO mcp_run (run_id, ticket_id, stage, server, schema_tokens, turns, ts) "
                        "VALUES (?,?,?,?,?,0,?)", (run_id, ticket_id, stage, server, schema_tokens, utcnow()))
        self.db.commit()

    def set_mcp_turns(self, run_id: int, turns: int) -> None:
        self.db.execute("UPDATE mcp_run SET turns=? WHERE run_id=?", (turns, run_id))
        self.db.commit()

    def add_mcp_calls(self, run_id: int, rows: Iterable[tuple]) -> None:
        """rows: (server, tool, calls, errors, result_tokens, duration_ms)."""
        self.db.executemany("INSERT OR REPLACE INTO mcp_calls (run_id, server, tool, calls, errors, result_tokens, "
                            "duration_ms) VALUES (?,?,?,?,?,?,?)", [(run_id, *r) for r in rows])
        self.db.commit()

    def mcp_runs_since(self, since_iso: str) -> list[dict[str, Any]]:
        q = ("SELECT m.*, r.cost_usd, r.input_tokens, r.output_tokens, r.cache_read_tokens, r.role FROM mcp_run m "
             "JOIN runs r ON r.id = m.run_id WHERE m.ts >= ? ORDER BY m.ts")
        return [dict(r) for r in self.db.execute(q, (since_iso,))]

    def mcp_calls_since(self, since_iso: str) -> list[dict[str, Any]]:
        q = ("SELECT c.*, m.ts, m.ticket_id, m.stage, r.cost_usd, r.input_tokens, r.output_tokens, r.cache_read_tokens FROM mcp_calls c "
             "JOIN mcp_run m ON m.run_id = c.run_id AND m.server = c.server "
             "JOIN runs r ON r.id = c.run_id WHERE m.ts >= ? ORDER BY m.ts")
        return [dict(r) for r in self.db.execute(q, (since_iso,))]

    def mcp_for_run(self, run_id: int) -> dict[str, list[dict[str, Any]]]:
        return {
            "servers": [dict(r) for r in self.db.execute("SELECT * FROM mcp_run WHERE run_id=? ORDER BY server", (run_id,))],
            "calls": [dict(r) for r in self.db.execute(
                "SELECT * FROM mcp_calls WHERE run_id=? ORDER BY server, tool", (run_id,))],
        }

    def mcp_stages(self) -> list[str]:
        """Stages that have any MCP row, sorted."""
        q = "SELECT DISTINCT stage FROM mcp_run WHERE stage IS NOT NULL ORDER BY stage"
        return [r[0] for r in self.db.execute(q)]

    def mcp_stage_history(self, stage: str, limit: int = 20) -> list[dict[str, Any]]:
        """The last `limit` runs of a stage with the MCP servers enabled in them, newest first, with calls per server."""
        q = ("SELECT m.run_id, m.server, m.schema_tokens, m.turns, COALESCE(SUM(c.calls), 0) AS calls "
             "FROM mcp_run m LEFT JOIN mcp_calls c ON c.run_id = m.run_id AND c.server = m.server "
             "WHERE m.stage = ? AND m.run_id IN (SELECT DISTINCT run_id FROM mcp_run WHERE stage = ? "
             "ORDER BY run_id DESC LIMIT ?) GROUP BY m.run_id, m.server")
        return [dict(r) for r in self.db.execute(q, (stage, stage, limit))]
