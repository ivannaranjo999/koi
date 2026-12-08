"""Runs record whether the brain was in context, and `koi cost` compares tokens per run with and without it."""

import datetime
import sqlite3

import pytest

from koi import ops
from koi.board import Board
from koi.budget import Gate
from koi.engine import Engine
from koi.store import Store

from conftest import FakeRunner

OLD_RUNS = """
CREATE TABLE runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL,
    role TEXT NOT NULL,
    model TEXT,
    status TEXT NOT NULL DEFAULT 'running',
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
    summary TEXT
);
"""


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def finished_run(store, role, brain, tokens, started_at=None):
    """A finished run with `tokens` split as input / cache read / output."""
    rid = store.add_run("T-001", role, "sonnet")
    store.update_run(rid, status="finished", brain=brain, input_tokens=tokens[0],
                     cache_read_tokens=tokens[1], output_tokens=tokens[2])
    if started_at:
        store.update_run(rid, started_at=started_at)
    return rid


@pytest.fixture
def env(cfg):
    return cfg, Store(cfg.db_path), Board(cfg.board_dir)


def test_old_schema_database_is_migrated_and_old_runs_count_as_no_brain(cfg):
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(cfg.db_path)
    old.executescript(OLD_RUNS)
    old.execute("INSERT INTO runs (ticket_id, role, started_at, status, input_tokens, output_tokens)"
                " VALUES ('T-001', 'planner', '2026-12-01T00:00:00+00:00', 'finished', 10, 5)")
    old.commit()
    old.close()

    store = Store(cfg.db_path)  # must not fail on the missing column
    cols = {row[1] for row in store.db.execute("PRAGMA table_info(runs)")}
    assert "brain" in cols
    assert store.runs("T-001")[0]["brain"] == 0
    assert Store(cfg.db_path).runs("T-001")[0]["brain"] == 0  # reopening is a no-op

    rid = store.add_run("T-002", "programmer", "sonnet")
    store.update_run(rid, brain=1)
    assert store.run(rid)["brain"] == 1


def test_tokens_by_brain_averages_finished_runs_per_role_and_flag(env):
    cfg, store, _ = env
    since = "2026-12-01T00:00:00+00:00"
    finished_run(store, "programmer", 1, (100, 50, 10), "2026-12-02T00:00:00+00:00")   # 160
    finished_run(store, "programmer", 1, (200, 0, 40), "2026-12-03T00:00:00+00:00")    # 240
    finished_run(store, "programmer", 0, (400, 0, 100), "2026-12-04T00:00:00+00:00")   # 500
    finished_run(store, "planner", 0, (10, 0, 10), "2026-11-01T00:00:00+00:00")        # before since
    store.add_run("T-001", "programmer", "sonnet")  # still running: not counted

    rows = {(r["role"], r["brain"]): (r["runs"], r["avg_tokens"]) for r in store.tokens_by_brain(since)}
    assert rows == {("programmer", 0): (1, 500), ("programmer", 1): (2, 200)}


def test_cost_text_compares_roles_with_both_kinds_of_runs(env):
    cfg, store, board = env
    now = _now()
    finished_run(store, "programmer", 1, (100, 0, 100), now)  # 200
    finished_run(store, "programmer", 1, (100, 0, 100), now)  # 200
    finished_run(store, "programmer", 0, (300, 0, 200), now)  # 500
    finished_run(store, "reviewer", 1, (10, 0, 10), now)      # only with brain: omitted

    text = ops.cost_text(cfg, store, board, "month")
    assert "with brain / without brain" in text
    line = next(ln for ln in text.splitlines() if ln.strip().startswith("programmer") and "with brain" in ln)
    assert "200 (runs=2)" in line and "without" in line and "500 (runs=1)" in line
    assert line.rstrip().endswith("-60%")
    assert not any(ln.strip().startswith("reviewer") and "with brain" in ln for ln in text.splitlines())


def test_cost_text_omits_comparison_without_both_sides(env):
    cfg, store, board = env
    assert "with brain" not in ops.cost_text(cfg, store, board, "month")
    finished_run(store, "programmer", 1, (100, 0, 100), _now())
    assert "with brain" not in ops.cost_text(cfg, store, board, "month")


class FixedBudget:
    def gate(self, fresh=False):
        return Gate(2, "test", None)

    def ticket_over_budget(self, tid):
        return False

    def run_budget_usd(self, tid):
        return None


def test_start_run_records_brain_only_when_brief_was_copied(cfg):
    store = Store(cfg.db_path)
    e = Engine(cfg, runner=FakeRunner(lambda role, spec: None), budget=FixedBudget(),
               notifier=lambda *a, **k: None, store=store)
    t = e.board.create("No brain yet")
    rid = e.start_run(e.board.get(t.id), "programmer")
    assert store.run(rid)["brain"] == 0

    cfg.brain_dir.mkdir(parents=True, exist_ok=True)
    (cfg.brain_dir / "Map.md").write_text("---\nupdated: 2026-12-08\n---\nmap only\n")
    t2 = e.board.create("Map but no brief")
    rid = e.start_run(e.board.get(t2.id), "programmer")
    assert store.run(rid)["brain"] == 0  # Brief.md is what counts

    (cfg.brain_dir / "Brief.md").write_text("---\nupdated: 2026-12-08\n---\nbrief\n")
    t3 = e.board.create("With brain")
    rid = e.start_run(e.board.get(t3.id), "programmer")
    assert store.run(rid)["brain"] == 1
