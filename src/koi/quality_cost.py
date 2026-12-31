"""What `models.quality_bias` is expected to cost, from the run history (no AI): the model each lifted kind of work
gets now against the one `quality_bias: cost` would pick (routing plus learning), times its runs per week."""

from __future__ import annotations

import datetime as dt

from koi import modelstats
from koi.config_models import TIERS

DAYS = 30


def _mean(costs: list[float]) -> float | None:
    return sum(costs) / len(costs) if costs else None


def estimate(store, cfg, harm: dict[int, float] | None = None, role: str | None = None,
             now: dt.datetime | None = None, days: int = DAYS) -> dict:
    """{bias, days, rows, total_week_delta}. One row per tool, role, size and risk that ran in the last `days` and whose
    model differs. $/run is the mean of that model's runs for the role and size, else for the role at any size
    (`approx`), else None; `total_week_delta` is None when a row has no estimate."""
    m = cfg.models
    out = {"bias": m.quality_bias, "days": days, "rows": [], "total_week_delta": 0.0}
    now = now or dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(days=days)).isoformat()
    counts: dict[tuple, int] = {}
    by_size: dict[tuple, list[float]] = {}
    by_role: dict[tuple, list[float]] = {}
    for r in store.db.execute(
            "SELECT COALESCE(tool, 'claude') AS tool, role, complexity, risk, model, cost_usd,"
            " COALESCE(escalated, 0) AS escalated FROM runs WHERE model IS NOT NULL AND status != 'running'"
            " AND fallback IS NULL AND started_at >= ?", (since,)):
        size = r["complexity"] if r["complexity"] in TIERS else m.default_complexity
        if not r["escalated"]:  # an escalated retry runs on the stronger model with any bias
            key = (r["tool"], r["role"], size, r["risk"] or "normal")
            counts[key] = counts.get(key, 0) + 1
        if r["cost_usd"]:
            by_size.setdefault((r["tool"], r["role"], size, r["model"]), []).append(r["cost_usd"])
            by_role.setdefault((r["tool"], r["role"], r["model"]), []).append(r["cost_usd"])

    lc = m.learning
    table = modelstats.scores(store, now, lc.half_life_days, harm, lc.damage_weight)
    stuck = modelstats.out_of_turns(store, now)
    for (tool, ro, size, risk), n in sorted(counts.items()):
        if (role and ro != role) or not m.lifted(ro, size, risk) or not modelstats.can_pick(cfg, tool, ro):
            continue
        before = modelstats.pick_now(table, stuck, cfg, tool, ro, size, risk, bias=False)[0]
        after = modelstats.pick_now(table, stuck, cfg, tool, ro, size, risk)[0]
        if before == after:
            continue
        cost, approx = {}, False
        for model in (before, after):
            cost[model] = _mean(by_size.get((tool, ro, size, model), []))
            if cost[model] is None:
                cost[model] = _mean(by_role.get((tool, ro, model), []))
                approx = approx or cost[model] is not None
        per_week = n / days * 7
        known = cost[before] is not None and cost[after] is not None
        out["rows"].append({
            "tool": tool, "role": ro, "complexity": size, "risk": risk, "before": before, "after": after,
            "cost_before": cost[before], "cost_after": cost[after], "approx": approx, "runs_per_week": per_week,
            "week_delta": per_week * (cost[after] - cost[before]) if known else None})
    deltas = [r["week_delta"] for r in out["rows"]]
    out["total_week_delta"] = None if None in deltas else sum(deltas)
    return out
