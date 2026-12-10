"""Learn which model is good enough per kind of work from the `runs` history. Pure functions, no AI.

A run is judged by the engine: quality 1 (good), 0 (bad) or NULL (unjudged, ignored here).
`scores` aggregates judged runs per (tool, role, complexity, risk, model); `choose` picks the cheapest
tier whose success rate is within `max_worse` of the best one.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass


@dataclass
class Score:
    rate: float  # recency-weighted success rate, 0..1
    samples: int  # judged runs
    avg_cost: float
    avg_tokens: float


@dataclass
class Choice:
    tier: int  # index into TIERS
    kind: str  # "learned" | "explore"
    reason: str


def _parse(ts: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(ts)
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def scores(store, now: dt.datetime | None = None, half_life_days: float = 30) -> dict[tuple, Score]:
    now = now or dt.datetime.now(dt.timezone.utc)
    acc: dict[tuple, list[float]] = {}  # key -> [weight, weighted good, n, cost, tokens]
    rows = store.db.execute(
        "SELECT COALESCE(tool, 'claude') AS tool, role, COALESCE(complexity, '') AS complexity,"
        " COALESCE(risk, '') AS risk, model, quality, started_at, cost_usd, input_tokens, output_tokens,"
        " cache_read_tokens FROM runs WHERE quality IS NOT NULL AND model IS NOT NULL")
    for r in rows:
        age_days = max(0.0, (now - _parse(r["started_at"])).total_seconds() / 86400)
        w = 0.5 ** (age_days / half_life_days)
        a = acc.setdefault((r["tool"], r["role"], r["complexity"], r["risk"], r["model"]), [0.0, 0.0, 0, 0.0, 0.0])
        a[0] += w
        a[1] += w * int(r["quality"])
        a[2] += 1
        a[3] += r["cost_usd"] or 0
        a[4] += (r["input_tokens"] or 0) + (r["output_tokens"] or 0) + (r["cache_read_tokens"] or 0)
    return {k: Score(a[1] / a[0] if a[0] else 0.0, int(a[2]), a[3] / a[2], a[4] / a[2]) for k, a in acc.items()}


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def choose(table: dict[tuple, Score], tool: str, role: str, complexity: str, risk: str, models: list[str],
           default_tier: int, cfg, explore_roll: float = 1.0, failures: int = 0) -> Choice | None:
    """Pick a tier index for the ticket, or None to keep the default routing.

    `models` lists the model of each tier (small, medium, large). Sensitive tickets never go below the
    default tier and never explore. `explore_roll` in [0, 1): below `cfg.explore_rate` tries the tier under
    the default, but only once the default is well known and the lower one is not."""
    def get(i: int) -> Score | None:
        return table.get((tool, role, complexity, risk, models[i]))

    sensitive = risk == "sensitive"
    cands = [i for i in range(len(models)) if (s := get(i)) and s.samples >= cfg.min_samples
             and not (sensitive and i < default_tier)]
    if len(cands) >= 2:
        best = max(cands, key=lambda i: get(i).rate)
        ok = [i for i in cands if get(i).rate >= get(best).rate - cfg.max_worse - 1e-9]
        pick = min(ok, key=lambda i: (round(get(i).avg_cost, 6), i))
        sp, sb = get(pick), get(best)
        n = sp.samples
        if pick == best:
            reason = f"learned: {models[pick]} {_pct(sp.rate)} best, ${sp.avg_cost:.2f}, n={n}"
        else:
            reason = (f"learned: {models[pick]} {_pct(sp.rate)} vs {models[best]} {_pct(sb.rate)}, "
                      f"${sp.avg_cost:.2f} vs ${sb.avg_cost:.2f}, n={n}")
        return Choice(pick, "learned", reason)
    if not sensitive and failures == 0 and default_tier > 0 and explore_roll < cfg.explore_rate:
        d, low = get(default_tier), get(default_tier - 1)
        if d and d.samples >= cfg.min_samples and (low is None or low.samples < cfg.min_samples):
            return Choice(default_tier - 1, "explore",
                          f"explore: {models[default_tier - 1]} instead of {models[default_tier]} "
                          f"({_pct(d.rate)}, n={d.samples}) to gather data")
    return None
