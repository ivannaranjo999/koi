"""Per-tool budgets (T-098): the Claude `/usage` gate applies to claude only; other tools have their own caps."""
from __future__ import annotations

import datetime as dt

import pytest

from koi import budget, executors, tool_hold
from koi.config import _build_tool_limits
from koi.store import Store
from test_engine import FixedBudget, make_engine

NOW = dt.datetime(2026, 12, 11, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
def api_tool(fake_tool):
    fake_tool.needs = executors.Needs(binary="fake", billing="api")
    return fake_tool


def add_runs(store, tool, n, cost=0.0):
    for _ in range(n):
        rid = store.add_run("T-1", "programmer", "m", tool=tool)
        store.db.execute("UPDATE runs SET started_at = ?, cost_usd = ? WHERE id = ?", (NOW.isoformat(), cost, rid))
    store.db.commit()


def test_cap_blocks_only_that_tool(cfg, api_tool):
    cfg.tool_limits = {"fake": {"runs_per_day": 2}}
    store = Store(cfg.db_path)
    add_runs(store, "fake", 1)
    assert budget.tool_gate(cfg, store, "fake", lambda: NOW).allowed > 0
    add_runs(store, "fake", 1)
    g = budget.tool_gate(cfg, store, "fake", lambda: NOW)
    assert g.allowed == 0 and "limit 2" in g.reason and g.resume_at > NOW
    assert budget.tool_gate(cfg, store, "claude", lambda: NOW).allowed > 0  # claude is not metered here
    assert budget.tool_gate(cfg, store, "command", lambda: NOW).allowed > 0


def test_null_tool_counts_as_claude_and_no_cap_means_open(cfg, api_tool):
    store = Store(cfg.db_path)
    add_runs(store, "fake", 50)
    assert budget.tool_gate(cfg, store, "fake", lambda: NOW).allowed > 0
    store.db.execute("UPDATE runs SET tool = NULL"); store.db.commit()
    assert store.runs_since("2026-01-01", "claude") == 50


def test_api_tool_cost_cap_counts_only_its_own_cost(cfg, api_tool):
    store = Store(cfg.db_path)
    add_runs(store, "claude", 1, cost=100.0)
    assert budget.tool_gate(cfg, store, "fake", lambda: NOW).allowed > 0
    add_runs(store, "fake", 1, cost=cfg.billing.per_day_usd)
    assert budget.tool_gate(cfg, store, "fake", lambda: NOW).allowed == 0


@pytest.mark.parametrize("billing", ["subscription", "none"])
def test_run_cap_applies_whatever_the_billing_but_money_caps_only_to_api(cfg, fake_tool, billing):
    fake_tool.needs = executors.Needs(binary="fake", billing=billing)
    store = Store(cfg.db_path)
    add_runs(store, "fake", 2, cost=cfg.billing.per_month_usd)
    g = budget.tool_gate(cfg, store, "fake", lambda: NOW)
    assert g.allowed > 0 and g.reason == "fake: not metered by koi"
    cfg.tool_limits = {"fake": {"runs_per_day": 2}}
    g = budget.tool_gate(cfg, store, "fake", lambda: NOW)
    assert g.allowed == 0 and g.reason.startswith("fake: 2 runs today")


def test_tool_hold_ends_by_itself(cfg, api_tool):
    store = Store(cfg.db_path)
    until = tool_hold.hold(store, "fake", NOW)
    g = budget.tool_gate(cfg, store, "fake", lambda: NOW)
    assert (g.allowed, g.reason, g.resume_at) == (0, "fake: usage limit reached", until)
    assert budget.tool_gate(cfg, store, "fake", lambda: until).allowed > 0


def test_tool_limits_validation():
    assert _build_tool_limits(None) == {}
    assert _build_tool_limits({"codex": {"runs_per_day": 20}}) == {"codex": {"runs_per_day": 20}}
    for bad in ({"nope": {"runs_per_day": 1}}, {"codex": {"runs_per_day": 0}}, {"codex": {"x": 1}}, ["codex"],
                {"codex": {"runs_per_day": "5"}}):
        with pytest.raises(ValueError):
            _build_tool_limits(bad)


def test_engine_runs_api_tool_while_claude_gate_closed_and_stops_at_cap(cfg, api_tool):
    cfg.tool = "fake"
    cfg.tool_limits = {"fake": {"runs_per_day": 1}}
    e = make_engine(cfg, lambda role, spec: None, FixedBudget(0))  # Claude gate closed
    e.board.create("A", status="planned", role="programmer")
    e.board.create("B", status="planned", role="programmer")
    e.tick()
    assert [r["tool"] for r in e.store.runs(limit=10)] == ["fake"]  # started despite the closed Claude gate
    for r in e.store.active_runs():
        e.store.db.execute("UPDATE runs SET status = 'done' WHERE id = ?", (r["id"],))
    e.store.db.commit()
    e.tick()
    assert len(e.store.runs(limit=10)) == 1  # cap of 1 per day reached
    assert any("limit 1" in ev["message"] for ev in e.store.events(50))
