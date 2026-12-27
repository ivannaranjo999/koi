"""SQLite store for machine data: runs, costs, events and coordinator state."""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from koi.store_damage import DAMAGE_SCHEMA, DamageStoreMixin
from koi.store_mcp import MCP_SCHEMA, McpStoreMixin
from koi.store_skills import SKILL_SCHEMA, SkillStoreMixin

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL,
    role TEXT NOT NULL,
    model TEXT,
    status TEXT NOT NULL DEFAULT 'running',  -- running | finished | failed | interrupted
    handle TEXT,
    workdir TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    cost_usd REAL DEFAULT 0,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    num_turns INTEGER DEFAULT 0,
    session_id TEXT,
    outcome TEXT,
    summary TEXT,
    brain INTEGER DEFAULT 0,  -- 1 when Brief.md was in the run's ctx/brain
    quality INTEGER,          -- 1 good, 0 bad, NULL unjudged
    complexity TEXT,
    risk TEXT,
    tool TEXT DEFAULT 'claude',
    model_reason TEXT,        -- why this model was chosen
    effort TEXT               -- thinking effort (koi.effort); NULL = before T-393 or a tool without levels
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ticket_id TEXT,
    kind TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS sweeps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    branch TEXT,
    sha TEXT,
    ok INTEGER NOT NULL,
    failing TEXT NOT NULL DEFAULT '[]',
    flaky TEXT NOT NULL DEFAULT '[]',
    duration_s REAL,
    command TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ticket_id TEXT,
    kind TEXT NOT NULL,      -- start, model, split, pacing, merge, resolver, release, retry, needs_human
    choice TEXT NOT NULL,
    reason TEXT NOT NULL,    -- plain words, at most REASON_MAX characters
    data TEXT                -- small JSON object, never secrets or prompts
);
CREATE INDEX IF NOT EXISTS decisions_ticket ON decisions (ticket_id, id);
CREATE TABLE IF NOT EXISTS issue_map (   -- ticket -> mirrored issue (T-223)
    ticket_id TEXT PRIMARY KEY,
    provider TEXT,
    number INTEGER,          -- NULL until the issue exists
    url TEXT,
    last_hash TEXT,
    last_sync REAL,
    fail_count INTEGER NOT NULL DEFAULT 0,
    next_try REAL
);
"""

REASON_MAX = 200


def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class Store(McpStoreMixin, DamageStoreMixin, SkillStoreMixin):
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.executescript(MCP_SCHEMA + SKILL_SCHEMA)
        self.db.executescript(DAMAGE_SCHEMA)
        self._migrate()
        self.db.commit()

    def _migrate(self) -> None:
        """Add columns that older databases lack (CREATE TABLE IF NOT EXISTS never alters a table)."""
        cols = {row[1] for row in self.db.execute("PRAGMA table_info(runs)")}
        if "brain" not in cols:
            # Runs recorded before the brain existed had no brain in context, so 0 is accurate.
            self.db.execute("ALTER TABLE runs ADD COLUMN brain INTEGER DEFAULT 0")
        # Model learning (T-075). NULL = unknown: older runs are never judged.
        for name, decl in (("quality", "INTEGER"), ("complexity", "TEXT"), ("risk", "TEXT"),
                           ("tool", "TEXT DEFAULT 'claude'"), ("model_reason", "TEXT"), ("effort", "TEXT"),
                           ("max_turns", "INTEGER"), ("fallback", "INTEGER"),  # the turn cap (T-522); 1 = ran on the fallback tool (T-177)
                           ("escalated", "INTEGER")):  # 1 = tier lifted by failures or a kept floor (T-290)
            if name not in cols:
                self.db.execute(f"ALTER TABLE runs ADD COLUMN {name} {decl}")

    # sweeps -------------------------------------------------------------
    def add_sweep(self, branch: str | None, sha: str | None, ok: bool, failing: list[str],
                  flaky: list[str], duration_s: float, command: str) -> int:
        cur = self.db.execute(
            "INSERT INTO sweeps (ts, branch, sha, ok, failing, flaky, duration_s, command)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (utcnow(), branch, sha, 1 if ok else 0, json.dumps(failing), json.dumps(flaky),
             duration_s, command))
        self.db.commit()
        return int(cur.lastrowid)

    def recent_sweeps(self, branch: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        """Newest first; `failing`/`flaky` decoded to lists, `ok` to bool."""
        q, args = "SELECT * FROM sweeps", []
        if branch is not None:
            q += " WHERE branch = ?"
            args.append(branch)
        rows = self.db.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ok"] = bool(d["ok"])
            d["failing"] = json.loads(d["failing"] or "[]")
            d["flaky"] = json.loads(d["flaky"] or "[]")
            out.append(d)
        return out

    # runs ---------------------------------------------------------------
    def add_run(self, ticket_id: str, role: str, model: str, *, complexity: str | None = None,
                risk: str | None = None, tool: str = "claude", model_reason: str | None = None,
                fallback: bool = False, escalated: bool = False, effort: str | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO runs (ticket_id, role, model, started_at, complexity, risk, tool, model_reason, fallback, escalated, effort)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ticket_id, role, model, utcnow(), complexity, risk, tool, model_reason, 1 if fallback else None,
             1 if escalated else None, effort),
        )
        self.db.commit()
        return int(cur.lastrowid)

    def last_run(self, ticket_id: str, role: str | tuple[str, ...]) -> sqlite3.Row | None:
        roles = (role,) if isinstance(role, str) else tuple(role)
        marks = ",".join("?" * len(roles))
        return self.db.execute(
            f"SELECT * FROM runs WHERE ticket_id = ? AND role IN ({marks}) ORDER BY id DESC LIMIT 1",
            (ticket_id, *roles)).fetchone()

    def set_quality(self, run_id: int, q: int) -> None:
        """Set only when unjudged, or when downgrading 1 -> 0."""
        self.db.execute("UPDATE runs SET quality = ? WHERE id = ? AND (quality IS NULL OR (quality = 1 AND ? = 0))",
                        (q, run_id, q))
        self.db.commit()

    def mark_good(self, ticket_id: str) -> None:
        """The ticket merged: every finished, still unjudged run of it counts as good."""
        self.db.execute("UPDATE runs SET quality = 1 WHERE ticket_id = ? AND quality IS NULL"
                        " AND status = 'finished' AND role != 'resolver' AND COALESCE(outcome, '') NOT LIKE 'max_turns%'", (ticket_id,))
        self.db.commit()

    def update_run(self, run_id: int, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE runs SET {cols} WHERE id = ?", (*fields.values(), run_id))
        self.db.commit()

    def run(self, run_id: int) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()

    def active_runs(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM runs WHERE status = 'running' ORDER BY id").fetchall()

    def runs(self, ticket_id: str | None = None, limit: int = 50) -> list[sqlite3.Row]:
        if ticket_id:
            return self.db.execute(
                "SELECT * FROM runs WHERE ticket_id = ? ORDER BY id DESC LIMIT ?", (ticket_id, limit)
            ).fetchall()
        return self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def cost_since(self, since_iso: str, tool: str | None = None) -> float:
        """Spend since a time; with `tool`, only that executor's runs (NULL tool = claude)."""
        sql, args = "SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE started_at >= ?", [since_iso]
        if tool:
            sql += " AND COALESCE(tool, 'claude') = ?"
            args.append(tool)
        return float(self.db.execute(sql, args).fetchone()[0])

    def runs_since(self, since_iso: str, tool: str) -> int:
        """Runs of one executor started since a time (NULL tool = claude)."""
        row = self.db.execute("SELECT COUNT(*) FROM runs WHERE started_at >= ? AND COALESCE(tool, 'claude') = ?",
                              (since_iso, tool)).fetchone()
        return int(row[0])

    def cost_for_ticket(self, ticket_id: str) -> float:
        row = self.db.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE ticket_id = ?", (ticket_id,)
        ).fetchone()
        return float(row[0])

    def cost_by_ticket(self, since_iso: str) -> list[sqlite3.Row]:
        """Per ticket with runs since `since_iso`: run count and cost, most expensive first."""
        return self.db.execute(
            "SELECT ticket_id, COUNT(*) AS runs, COALESCE(SUM(cost_usd), 0) AS cost FROM runs"
            " WHERE started_at >= ? GROUP BY ticket_id ORDER BY cost DESC, ticket_id",
            (since_iso,),
        ).fetchall()

    def top_runs(self, since_iso: str, limit: int = 5) -> list[sqlite3.Row]:
        """The most expensive runs since `since_iso` (runs with no cost are left out)."""
        return self.db.execute(
            "SELECT id, ticket_id, role, model, COALESCE(num_turns, 0) AS turns,"
            " COALESCE(cache_read_tokens, 0) AS cache_read, COALESCE(cost_usd, 0) AS cost FROM runs"
            " WHERE started_at >= ? AND COALESCE(cost_usd, 0) > 0 ORDER BY cost DESC, id DESC LIMIT ?",
            (since_iso, limit),
        ).fetchall()

    def cost_by_role(self, since_iso: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT role, COUNT(*) AS runs, SUM(cost_usd) AS cost, SUM(input_tokens + cache_read_tokens) AS input,"
            " SUM(output_tokens) AS output FROM runs WHERE started_at >= ? GROUP BY role ORDER BY cost DESC",
            (since_iso,),
        ).fetchall()

    def tokens_by_brain(self, since_iso: str) -> list[sqlite3.Row]:
        """Per role and brain flag (0/1): finished runs and their average tokens per run (input + cache read + output)."""
        return self.db.execute(
            "SELECT role, COALESCE(brain, 0) AS brain, COUNT(*) AS runs,"
            " AVG(COALESCE(input_tokens, 0) + COALESCE(cache_read_tokens, 0) + COALESCE(output_tokens, 0)) AS avg_tokens"
            " FROM runs WHERE started_at >= ? AND status != 'running'"
            " GROUP BY role, COALESCE(brain, 0) ORDER BY role, brain",
            (since_iso,),
        ).fetchall()

    def resolutions(self, since_iso: str | None = None, ticket_id: str | None = None) -> list[dict]:
        """Merge outcomes by conflict kind, from `conflict` events (auto | resolver | builder; failed
        resolver tries are skipped) and `merge` events (kind=none, clean merges). Each: ts, ticket, kind,
        files, cost. Each resolver run (successful or failed try) is counted once, on the ticket's first
        resolver/builder outcome at or after the run's start; builder cost adds the ticket's non-resolver runs
        after the handoff, up to its next conflict/merge event."""
        q, args = "SELECT * FROM events WHERE kind IN ('conflict', 'merge')", []
        if since_iso:
            q += " AND ts >= ?"
            args.append(since_iso)
        if ticket_id:
            q += " AND ticket_id = ?"
            args.append(ticket_id)
        rows = self.db.execute(q + " ORDER BY id", args).fetchall()
        out: list[dict] = []
        for i, e in enumerate(rows):
            m = re.match(r"(?:resolution|kind)=(\w+)(?: files=(\S*))?", e["message"])
            kind = "" if not m else "builder" if m[1] == "programmer" else m[1]  # programmer: until T-556, one kind
            if kind not in ("none", "auto", "resolver", "builder") or "failed:" in e["message"]:
                continue
            out.append({"ts": e["ts"], "ticket": e["ticket_id"], "kind": kind, "files": m[2] or "", "cost": 0.0,
                        "end": next((x["ts"] for x in rows[i + 1:] if x["ticket_id"] == e["ticket_id"]), None)})
        # Each resolver run is counted once: on the ticket's first resolver/builder outcome at or after its start.
        takers: dict[str, list[dict]] = {}
        for r in out:
            if r["kind"] in ("resolver", "builder"):
                takers.setdefault(r["ticket"], []).append(r)
        for tid, rs in takers.items():
            for run in self.db.execute("SELECT started_at, cost_usd FROM runs WHERE ticket_id = ? AND role = 'resolver'",
                                       (tid,)).fetchall():
                r = next((x for x in rs if run["started_at"] and x["ts"] >= run["started_at"]), None)
                if r is not None:
                    r["cost"] += float(run["cost_usd"] or 0)
        for r in out:
            if r["kind"] == "builder":
                r["cost"] += float(self.db.execute(
                    "SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE ticket_id = ? AND role != 'resolver' "
                    "AND started_at >= ? AND (? IS NULL OR started_at < ?)",
                    (r["ticket"], r["ts"], r["end"], r["end"])).fetchone()[0])
        for r in out:
            r.pop("end")
        return out

    # issue mirror -------------------------------------------------------
    def issue_map_get(self, ticket_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM issue_map WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return dict(row) if row else None

    def issue_map_set(self, ticket_id: str, **fields: Any) -> None:
        """Insert or update the mapping row; only the given columns change."""
        cols = {"provider", "number", "url", "last_hash", "last_sync", "fail_count", "next_try"}
        bad = set(fields) - cols
        if bad:
            raise ValueError(f"unknown issue_map columns: {sorted(bad)}")
        self.db.execute("INSERT OR IGNORE INTO issue_map (ticket_id) VALUES (?)", (ticket_id,))
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.db.execute(f"UPDATE issue_map SET {sets} WHERE ticket_id = ?",
                            (*fields.values(), ticket_id))
        self.db.commit()

    def issue_map_all(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM issue_map ORDER BY ticket_id")]

    # events -------------------------------------------------------------
    def event(self, kind: str, message: str, ticket_id: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO events (ts, ticket_id, kind, message) VALUES (?, ?, ?, ?)",
            (utcnow(), ticket_id, kind, message),
        )
        self.db.commit()

    def events(self, limit: int = 20, kinds: Iterable[str] = (), ticket_id: str | None = None) -> list[sqlite3.Row]:
        """The newest events first; only these `kinds` and this ticket when given."""
        kinds = list(kinds)
        where, args = [], []
        if kinds:
            where.append(f"kind IN ({', '.join('?' * len(kinds))})")
            args += kinds
        if ticket_id:
            where.append("ticket_id = ?")
            args.append(ticket_id)
        sql = "SELECT * FROM events" + (f" WHERE {' AND '.join(where)}" if where else "")
        return self.db.execute(f"{sql} ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()

    def events_of_kind(self, kind: str, limit: int = 500) -> list[sqlite3.Row]:
        """Newest `kind` events only, so busy projects do not push them out of a fixed window (T-267)."""
        return self.db.execute("SELECT * FROM events WHERE kind = ? ORDER BY id DESC LIMIT ?",
                               (kind, limit)).fetchall()

    def ai_merged(self, ticket_id: str) -> bool:
        """True when an AI (conflict resolver or builder) took part in this ticket's merges."""
        return self.db.execute(
            "SELECT 1 FROM events WHERE ticket_id = ? AND kind = 'conflict' AND (message LIKE 'resolution=resolver%' "
            "OR message LIKE 'resolution=builder%' OR message LIKE 'resolution=programmer%') LIMIT 1",
            (ticket_id,)).fetchone() is not None

    # decisions ----------------------------------------------------------
    def decision(self, kind: str, choice: str, reason: str, ticket_id: str | None = None,
                 data: dict[str, Any] | None = None) -> None:
        """One structured record per decision koi takes. Never raises: a record must not change the flow."""
        reason = " ".join(str(reason or "").split()) or "no reason given"
        if len(reason) > REASON_MAX:
            reason = reason[:REASON_MAX - 1].rstrip() + "…"
        try:
            blob = json.dumps(data, default=str, sort_keys=True) if data else None
            self.db.execute(
                "INSERT INTO decisions (ts, ticket_id, kind, choice, reason, data) VALUES (?, ?, ?, ?, ?, ?)",
                (utcnow(), ticket_id, kind, str(choice)[:80], reason, blob))
            self.db.commit()
        except (sqlite3.Error, TypeError, ValueError):
            pass

    def decisions(self, ticket_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Newest first; `data` is decoded to a dict ({} when none)."""
        if ticket_id is None:
            rows = self.db.execute("SELECT * FROM decisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = self.db.execute("SELECT * FROM decisions WHERE ticket_id = ? ORDER BY id DESC LIMIT ?",
                                   (ticket_id, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["data"] = json.loads(d["data"]) if d["data"] else {}
            except ValueError:
                d["data"] = {}
            out.append(d)
        return out

    # state --------------------------------------------------------------
    def get(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set(self, key: str, value: str | None) -> None:
        if value is None:
            self.db.execute("DELETE FROM state WHERE key = ?", (key,))
        else:
            self.db.execute(
                "INSERT INTO state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        self.db.commit()

    def state_prefix(self, prefix: str) -> dict[str, str]:
        """Every key that starts with `prefix`, with its value. substr, not LIKE: "_" is a LIKE wildcard."""
        return dict(self.db.execute("SELECT key, value FROM state WHERE substr(key, 1, ?) = ? ORDER BY key",
                                    (len(prefix), prefix)).fetchall())
