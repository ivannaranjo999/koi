"""The expected cost of `models.quality_bias` (T-388)."""

import datetime as dt

import pytest

from koi import quality_cost
from koi.config import _build_models
from koi.store import Store


@pytest.fixture(autouse=True)
def quality(cfg):
    cfg.models = _build_models({"quality_bias": "quality"})


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "k.db")


def add(store, role, model, n, cost, size="medium", risk="normal", days_ago=1, **fields):
    at = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)).isoformat()
    for _ in range(n):
        rid = store.add_run("T-0", role, model, complexity=size, risk=risk, tool="claude")
        store.update_run(rid, status="finished", cost_usd=cost, started_at=at, **fields)


def test_routing_change_times_runs_per_week(cfg, store):
    add(store, "reviewer", "sonnet", 25, 1.0)
    add(store, "reviewer", "opus", 5, 3.0)
    add(store, "reviewer", "sonnet", 9, 50.0, days_ago=40)  # too old
    add(store, "reviewer", "haiku", 9, 0.1, size="small")  # not lifted
    add(store, "tester", "haiku", 9, 0.1)
    est = quality_cost.estimate(store, cfg)
    assert est["bias"] == "quality" and len(est["rows"]) == 1
    r = est["rows"][0]
    assert (r["before"], r["after"], r["cost_before"], r["cost_after"], r["approx"]) == ("sonnet", "opus", 1.0, 3.0, False)
    assert r["runs_per_week"] == pytest.approx(7) and est["total_week_delta"] == pytest.approx(14)


def test_before_is_what_learning_would_pick(cfg, store):
    add(store, "reviewer", "haiku", 10, 0.2, quality=1)
    add(store, "reviewer", "sonnet", 10, 1.0, quality=1)
    add(store, "reviewer", "opus", 10, 2.2, quality=1)
    r = quality_cost.estimate(store, cfg)["rows"][0]
    assert (r["before"], r["after"], r["week_delta"]) == ("haiku", "opus", pytest.approx(14))


def test_fallback_to_other_sizes_and_unknown(cfg, store):
    add(store, "reviewer", "sonnet", 30, 1.0)
    assert quality_cost.estimate(store, cfg)["total_week_delta"] is None  # no opus run at all
    add(store, "reviewer", "opus", 2, 2.0, size="small")
    r = quality_cost.estimate(store, cfg)["rows"][0]
    assert r["approx"] and r["cost_after"] == 2.0 and r["week_delta"] == pytest.approx(7)


def test_escalated_runs_are_not_extra_work(cfg, store):
    add(store, "reviewer", "sonnet", 30, 1.0)
    add(store, "reviewer", "opus", 30, 2.0, escalated=1)
    assert quality_cost.estimate(store, cfg)["rows"][0]["runs_per_week"] == pytest.approx(7)


def test_no_rows_without_a_change(cfg, store):
    add(store, "reviewer", "sonnet", 10, 1.0)
    add(store, "reviewer", "sonnet", 10, 1.0)
    assert [r["role"] for r in quality_cost.estimate(store, cfg, role="reviewer")["rows"]] == ["reviewer"]
    cfg.roles["reviewer"].model = "sonnet"  # fixed by the user
    cfg.models = _build_models({"quality_bias": "quality", "routing": {"reviewer": {"medium": "medium"}}})
    est = quality_cost.estimate(store, cfg)
    assert est["rows"] == [] and est["total_week_delta"] == 0
    cfg.models = _build_models({"quality_bias": "cost"})
    assert quality_cost.estimate(store, cfg)["rows"] == []


def test_the_builder_has_an_expected_cost(cfg, store):
    """`quality` builds medium tickets on opus; with `cost` they would run on sonnet (T-581)."""
    add(store, "builder", "sonnet", 6, 1.0)
    add(store, "builder", "opus", 24, 3.0)
    r = quality_cost.estimate(store, cfg)["rows"][0]
    assert (r["role"], r["before"], r["after"], r["week_delta"]) == ("builder", "sonnet", "opus", pytest.approx(14))
    cfg.models = _build_models({"quality_bias": "balanced"})
    assert quality_cost.estimate(store, cfg)["rows"] == []


def test_balanced_pays_only_for_sensitive_medium_builds(cfg, store):
    cfg.models = _build_models({})
    for risk in ("normal", "sensitive"):
        add(store, "builder", "sonnet", 24, 1.0, risk=risk)
        add(store, "builder", "opus", 6, 3.0, risk=risk)
        add(store, "reviewer", "sonnet", 30, 1.0, risk=risk)
    est = quality_cost.estimate(store, cfg)
    assert [(r["role"], r["risk"], r["before"], r["after"]) for r in est["rows"]] == [("builder", "sensitive", "sonnet", "opus")]
    assert est["bias"] == "balanced" and est["total_week_delta"] == pytest.approx(14)
