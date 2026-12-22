"""`koi cost`: cost per ticket and the 5 most expensive runs, on a seeded store (old rows show `-`)."""

import datetime
import sqlite3

import pytest

from koi import cli, config as config_mod, ops, projects
from koi.board import Board
from koi.views import cost as cost_view
from koi.store import Store


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def run(store, ticket, role, cost, *, model="sonnet", turns=None, cache=None, started_at=None):
    rid = store.add_run(ticket, role, model)
    fields = {"cost_usd": cost, "status": "finished"}
    if turns is not None:
        fields["num_turns"] = turns
    if cache is not None:
        fields["cache_read_tokens"] = cache
    if started_at:
        fields["started_at"] = started_at
    store.update_run(rid, **fields)
    return rid


@pytest.fixture
def env(cfg):
    return cfg, Store(cfg.db_path), Board(cfg.board_dir)


def seed(store):
    run(store, "T-001", "planner", 0.10, turns=5, cache=1000)
    run(store, "T-002", "programmer", 3.00, model="opus", turns=30, cache=2_500_000)
    run(store, "T-002", "reviewer", 0.80, turns=12, cache=400_000)
    run(store, "T-003", "programmer", 1.50, model="sonnet", turns=18, cache=90_000)
    run(store, "T-001", "tester", 0.05, turns=3, cache=10_000)
    run(store, "T-004", "uiux", 0.20, turns=7, cache=0)
    run(store, "T-005", "programmer", 2.00, turns=22, cache=60_000)
    run(store, "T-006", "planner", 0.0)  # cost 0: never in the top runs


def test_ticket_table_is_sorted_by_cost_with_run_counts(env):
    _, store, _ = env
    seed(store)
    tickets = store.cost_by_ticket(_since())
    assert [(t["ticket_id"], t["runs"]) for t in tickets] == [
        ("T-002", 2), ("T-005", 1), ("T-003", 1), ("T-004", 1), ("T-001", 2), ("T-006", 1)]
    assert tickets[0]["cost"] == pytest.approx(3.80)


def test_top_runs_are_the_five_most_expensive_with_zero_cost_left_out(env):
    _, store, _ = env
    seed(store)
    top = store.top_runs(_since(), 5)
    assert [(r["ticket_id"], round(r["cost"], 2)) for r in top] == [
        ("T-002", 3.00), ("T-005", 2.00), ("T-003", 1.50), ("T-002", 0.80), ("T-004", 0.20)]
    assert top[0]["model"] == "opus" and top[0]["turns"] == 30 and top[0]["cache_read"] == 2_500_000
    assert all(r["cost"] > 0 for r in store.top_runs(_since(), 50))


def test_cost_text_prints_both_tables(env):
    cfg, store, board = env
    seed(store)
    text = cost_view.render(cost_view.data(cfg, store, board, "month"))
    assert "TICKETS, MOST EXPENSIVE FIRST" in text and "MOST EXPENSIVE RUNS" in text
    tickets_part, runs_part = text.split("MOST EXPENSIVE RUNS")
    assert tickets_part.index("T-002") < tickets_part.index("T-005") < tickets_part.index("T-003")
    row = next(line for line in runs_part.splitlines() if " T-002 " in line and "$" in line)
    assert "opus" in row and " 30 " in row and "$3.00" in row
    assert "$0.10" not in runs_part and "$0.05" not in runs_part  # 6th and 7th most expensive


def test_phone_cost_is_short_ascii(env):
    cfg, store, board = env
    seed(store)
    text = cost_view.phone(cost_view.data(cfg, store, board, "month"))
    assert text.isascii() and "Top tickets:" in text
    assert text.index("T-002") < text.index("T-005")
    assert len([ln for ln in text.split("Top tickets:")[1].splitlines() if ln.startswith("T-")]) == 5


def test_old_rows_without_turns_or_cache_show_dash(cfg):
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(cfg.db_path)
    old.executescript("""
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL, role TEXT NOT NULL,
            model TEXT, status TEXT NOT NULL DEFAULT 'running', handle TEXT, workdir TEXT,
            started_at TEXT NOT NULL, ended_at TEXT, cost_usd REAL DEFAULT 0,
            input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
            cache_read_tokens INTEGER DEFAULT 0, num_turns INTEGER DEFAULT 0,
            session_id TEXT, outcome TEXT, summary TEXT);
    """)
    old.execute("INSERT INTO runs (ticket_id, role, model, started_at, status, cost_usd, num_turns,"
                " cache_read_tokens) VALUES ('T-001', 'programmer', NULL, ?, 'finished', 0.75, NULL, NULL)",
                (_now(),))
    old.commit()
    old.close()

    store = Store(cfg.db_path)  # migrates, old row keeps NULLs
    board = Board(cfg.board_dir)
    text = cost_view.render(cost_view.data(cfg, store, board, "month"))
    runs_part = text.split("MOST EXPENSIVE RUNS")[1]
    row = next(line for line in runs_part.splitlines() if " T-001 " in line)
    fields = row.split()  # run, ticket, role, model, turns, cached tokens, cost
    assert fields[3:6] == ["-", "-", "-"]  # model, turns and cached tokens are unknown


def test_no_runs_in_period_prints_no_tables(env):
    cfg, store, board = env
    run(store, "T-001", "planner", 1.0, started_at="2001-01-01T00:00:00+00:00")
    text = cost_view.render(cost_view.data(cfg, store, board, "month"))
    assert "TICKETS" not in text and "MOST EXPENSIVE" not in text


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def test_koi_cost_command_prints_tables(proj, capsys):
    store = Store(proj.db_path)
    seed(store)
    assert cli.main(["cost"]) == 0
    out = capsys.readouterr().out
    assert "TICKETS, MOST EXPENSIVE FIRST" in out and "MOST EXPENSIVE RUNS" in out
    assert "RUN  TICKET  ROLE" in out


def _since():
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
