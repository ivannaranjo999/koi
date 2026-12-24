"""Learn which model is good enough per kind of work from the `runs` history. Pure functions, no AI.

A run is judged by the engine: quality 1 (good), 0 (bad) or NULL (unjudged, ignored here).
`scores` aggregates judged runs per (tool, role, complexity, risk, model); `choose` picks the cheapest
tier whose success rate, lowered by the damage its good runs did (`damage_report.harm`), is within `max_worse` of the best one.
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
    damage: float = 0.0  # recency-weighted share of damage (0..1) in the runs judged good
    value: float | None = None  # success rate after damage: what `choose` compares

    def __post_init__(self) -> None:
        if self.value is None:
            self.value = self.rate


@dataclass
class Choice:
    tier: int  # index into TIERS
    kind: str  # "learned" | "explore"
    reason: str


OUT_OF_TURNS = ("max_turns", "max_turns_continue")  # run outcomes: the turn cap was too small, not the model weak
STUCK_MIN_RUNS = 3  # out-of-turns runs in the last STUCK_DAYS before a model counts as stuck for a stage
STUCK_DAYS = 14
CAP_DAYS = 60
CAP_MIN_SAMPLES = 5


def _parse(ts: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(ts)
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def scores(store, now: dt.datetime | None = None, half_life_days: float = 30,
           harm: dict[int, float] | None = None, damage_weight: float = 1.0) -> dict[tuple, Score]:
    """`harm` (run id -> 0..1, `damage_report.harm`) lowers what a run judged good counts for; a bad run already counts 0."""
    now = now or dt.datetime.now(dt.timezone.utc)
    acc: dict[tuple, list[float]] = {}  # key -> [weight, weighted good, n, cost, tokens, weighted harm]
    rows = store.db.execute(
        "SELECT id, COALESCE(tool, 'claude') AS tool, role, COALESCE(complexity, '') AS complexity,"
        " COALESCE(risk, '') AS risk, model, quality, started_at, cost_usd, input_tokens, output_tokens,"
        " cache_read_tokens FROM runs WHERE quality IS NOT NULL AND model IS NOT NULL"
        " AND COALESCE(outcome, '') NOT IN ('max_turns', 'max_turns_continue')"  # cap too small, not model quality
        " AND fallback IS NULL AND COALESCE(escalated, 0) = 0")  # fallback runs (T-177) never teach the primary tool's table; escalated retries (T-290) are no first-try evidence
    for r in rows:
        age_days = max(0.0, (now - _parse(r["started_at"])).total_seconds() / 86400)
        w = 0.5 ** (age_days / half_life_days)
        a = acc.setdefault((r["tool"], r["role"], r["complexity"], r["risk"], r["model"]),
                           [0.0, 0.0, 0, 0.0, 0.0, 0.0])
        a[0] += w
        a[1] += w * int(r["quality"])
        a[5] += w * int(r["quality"]) * (harm or {}).get(r["id"], 0.0)
        a[2] += 1
        a[3] += r["cost_usd"] or 0
        a[4] += (r["input_tokens"] or 0) + (r["output_tokens"] or 0) + (r["cache_read_tokens"] or 0)
    return {k: Score(a[1] / a[0] if a[0] else 0.0, int(a[2]), a[3] / a[2], a[4] / a[2],
                     a[5] / a[1] if a[1] else 0.0, (a[1] - damage_weight * a[5]) / a[0] if a[0] else 0.0)
            for k, a in acc.items()}


def out_of_turns(store, now: dt.datetime | None = None, days: int = STUCK_DAYS) -> dict[tuple, tuple[int, int]]:
    """(tool, role, complexity, model) -> (runs that ran out of turns, all finished runs) in the last `days`."""
    now = now or dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(days=days)).isoformat()
    out: dict[tuple, tuple[int, int]] = {}
    for r in store.db.execute(
            "SELECT COALESCE(tool, 'claude') AS tool, role, COALESCE(complexity, '') AS complexity, model,"
            " COUNT(*) AS n, SUM(COALESCE(outcome, '') IN ('max_turns', 'max_turns_continue')) AS oot FROM runs"
            " WHERE model IS NOT NULL AND status != 'running' AND fallback IS NULL AND started_at >= ?"
            " GROUP BY 1, 2, 3, 4", (since,)):
        out[(r["tool"], r["role"], r["complexity"], r["model"])] = (int(r["oot"] or 0), int(r["n"]))
    return out


def is_stuck(stats: tuple[int, int] | None) -> bool:
    """>= 3 out-of-turns runs and more than half of the model's runs for this stage."""
    return bool(stats) and stats[0] >= STUCK_MIN_RUNS and stats[0] * 2 > stats[1]


def turn_cap(store, role: str, complexity: str, base: int, cfg, now: dt.datetime | None = None,
             tool: str = "claude") -> tuple[int, str]:
    """(turn cap, why) for a run. `base` (the role's max_turns) is the floor. With >= 5 finished runs of `tool` for this
    role and complexity in the last 60 days: ceil(1.25 * p90 turns). Runs that ran out of turns count with the
    turns they used, so the cap grows. Without history: base times a complexity factor (small 1.0, medium 1.25,
    large 1.5), plus 50% for uiux (screenshots). Never above `cfg.max_turns_cap` (0 = 3x base), never below
    base. `cfg.learn_turns: false` returns base."""
    if not getattr(cfg, "learn_turns", True):
        return base, "fixed role cap"
    top = int(getattr(cfg, "max_turns_cap", 0) or 0) or 3 * base
    now = now or dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(days=CAP_DAYS)).isoformat()
    turns = sorted(r[0] for r in store.db.execute(
        "SELECT num_turns FROM runs WHERE role = ? AND COALESCE(complexity, '') = ? AND num_turns > 0"
        " AND status != 'running' AND fallback IS NULL AND started_at >= ? AND COALESCE(tool, 'claude') = ?",
        (role, complexity, since, tool)))
    if len(turns) >= CAP_MIN_SAMPLES:
        p90 = turns[max(0, math.ceil(0.9 * len(turns)) - 1)]
        want, why = math.ceil(1.25 * p90), f"1.25 x p90 {p90} turns of {len(turns)} runs"
    else:
        f = {"small": 1.0, "medium": 1.25, "large": 1.5}.get(complexity, 1.0) * (1.5 if role == "uiux" else 1.0)
        want, why = math.ceil(base * f), f"no history: base x {f:g}"
    cap = max(base, min(want, top))
    return cap, why + ("" if cap == want else f", bounded to {cap}")


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _rate(s: Score) -> str:
    return _pct(s.rate) + (f" ({_pct(s.value)} after damage)" if s.value < s.rate - 0.005 else "")


def choose(table: dict[tuple, Score], tool: str, role: str, complexity: str, risk: str, models: list[str],
           default_tier: int, cfg, explore_roll: float = 1.0, failures: int = 0, stuck: dict | None = None,
           no_lower: bool = False) -> Choice | None:
    """Pick a tier index for the ticket, or None to keep the default routing.

    `models` lists the model of each tier (small, medium, large). Sensitive tickets and `no_lower`
    (work `models.quality_bias` lifts) never go below the default tier and never explore. `explore_roll` in
    [0, 1): below `cfg.explore_rate` tries the tier under the default, but only once the default is well known and the lower one is not."""
    def get(i: int) -> Score | None:
        return table.get((tool, role, complexity, risk, models[i]))

    no_lower = no_lower or risk == "sensitive"
    # a model that keeps running out of turns for this stage is never routed down to
    skipped = [i for i in range(default_tier) if is_stuck((stuck or {}).get((tool, role, complexity, models[i])))]
    skip_note = "; ".join(f"skipped {models[i]}: ran out of turns" for i in skipped)
    cands = [i for i in range(len(models)) if (s := get(i)) and s.samples >= cfg.min_samples
             and not (no_lower and i < default_tier) and i not in skipped]
    if len(cands) >= 2:
        best = max(cands, key=lambda i: get(i).value)
        ok = [i for i in cands if get(i).value >= get(best).value - cfg.max_worse - 1e-9]
        pick = min(ok, key=lambda i: (round(get(i).avg_cost, 6), i))
        sp, sb = get(pick), get(best)
        n = sp.samples
        if pick == best:
            reason = f"learned: {models[pick]} {_rate(sp)} best, ${sp.avg_cost:.2f}, n={n}"
        else:
            reason = (f"learned: {models[pick]} {_rate(sp)} vs {models[best]} {_rate(sb)}, "
                      f"${sp.avg_cost:.2f} vs ${sb.avg_cost:.2f}, n={n}")
        return Choice(pick, "learned", reason + (f"; {skip_note}" if skip_note else ""))
    if not no_lower and failures == 0 and default_tier > 0 and explore_roll < cfg.explore_rate \
            and (default_tier - 1) not in skipped:
        d, low = get(default_tier), get(default_tier - 1)
        if d and d.samples >= cfg.min_samples and (low is None or low.samples < cfg.min_samples):
            return Choice(default_tier - 1, "explore",
                          f"explore: {models[default_tier - 1]} instead of {models[default_tier]} "
                          f"({_pct(d.rate)}, n={d.samples}) to gather data")
    if skipped:
        return Choice(default_tier, "learned", skip_note)
    return None


def can_pick(cfg, tool: str, role: str) -> bool:
    """False for a command stage or an unknown role or tool: there is no model to pick."""
    from koi import executors
    return role in cfg.roles and tool in executors.project_names()


def pick_now(table: dict[tuple, Score], stuck: dict, cfg, tool: str, role: str, complexity: str, risk: str,
             bias: bool = True) -> tuple[str, str]:
    """(model, reason) a first run of this kind of work gets now, without an explore roll. `bias=False`: what it
    would get with `models.quality_bias: cost`."""
    from koi.config_models import TIERS, shown

    m = cfg.models
    lc = m.learning
    own = getattr(cfg, "local", None) if tool == "local-ai" else None  # its default is a named model
    models = [x or (own.model if own else "") or shown(x, tool) for x in m.names(tool)]
    cx = complexity if complexity in TIERS else m.default_complexity
    routing = m.routing if bias else m.cost_routing
    default = TIERS.index(routing.get(role, {}).get(cx, "medium"))
    if risk == "sensitive":
        default = max(default, TIERS.index("medium"))
    if cfg.roles[role].model != "auto":
        return shown(m.fixed(cfg.roles[role].model, tool), tool), f"fixed by {role} config"
    if bias and m.lifted(role, cx):
        return models[default], f"default routing: quality_bias {m.quality_bias} → {models[default]}"
    if not lc.enabled:
        return models[default], f"default routing: learning is off → {models[default]}"
    if not m.can_learn(tool):
        return models[default], f"default routing (learning off: {tool} tiers share one model) → {models[default]}"
    c = choose(table, tool, role, complexity, risk, models, default, lc, stuck=stuck)
    if c is not None:
        return models[max(c.tier, default) if risk == "sensitive" else c.tier], c.reason
    return models[default], f"default routing: too few samples (needs {lc.min_samples} judged runs) → {models[default]}"


def default_model(cfg, tool: str, role: str, complexity: str, risk: str) -> str:
    """The configured model for this kind of work, before anything learned."""
    from koi.config_models import TIERS, shown

    m = cfg.models
    if cfg.roles[role].model != "auto":
        return shown(m.fixed(cfg.roles[role].model, tool), tool)
    own = getattr(cfg, "local", None) if tool == "local-ai" else None
    tier = TIERS.index(m.routing.get(role, {}).get(complexity, "medium"))
    if risk == "sensitive":
        tier = max(tier, TIERS.index("medium"))
    return m.names(tool)[tier] or (own.model if own else "") or shown("", tool)


def report(store, cfg, now: dt.datetime | None = None, harm: dict[int, float] | None = None,
           bug_ids: set[str] = frozenset()) -> dict:
    """What has been learned, for `koi models` and the dashboard: `rows` (one per tool/role/complexity/risk/model
    with judged/total runs), `picks` (what `choose` would pick now per role/complexity/risk, no explore roll) and
    `effort` (koi.effortstats).
    `bug_ids`: tickets of kind bug, they have their own effort level."""
    from koi import effort, effortstats
    from koi.config_models import TIERS

    m = cfg.models
    lc = m.learning
    table = scores(store, now, lc.half_life_days, harm, lc.damage_weight)
    totals = {(r["tool"], r["role"], r["complexity"], r["risk"], r["model"]): r["n"] for r in store.db.execute(
        "SELECT COALESCE(tool, 'claude') AS tool, role, COALESCE(complexity, '') AS complexity,"
        " COALESCE(risk, '') AS risk, model, COUNT(*) AS n FROM runs WHERE model IS NOT NULL GROUP BY 1, 2, 3, 4, 5")}
    oot = {(r["tool"], r["role"], r["complexity"], r["risk"], r["model"]): r["n"] for r in store.db.execute(
        "SELECT COALESCE(tool, 'claude') AS tool, role, COALESCE(complexity, '') AS complexity,"
        " COALESCE(risk, '') AS risk, model, COUNT(*) AS n FROM runs WHERE model IS NOT NULL"
        " AND outcome IN ('max_turns', 'max_turns_continue') GROUP BY 1, 2, 3, 4, 5")}
    stuck = out_of_turns(store, now)
    keys = sorted(set(table) | set(totals))
    rows = []
    for k in keys:
        s = table.get(k)
        rows.append({"tool": k[0], "role": k[1], "complexity": k[2], "risk": k[3], "model": k[4],
                     "judged": s.samples if s else 0, "total": totals.get(k, 0), "out_of_turns": oot.get(k, 0),
                     "success_rate": round(s.rate, 4) if s else None,
                     "damage": round(s.damage, 4) if s else None,
                     "avg_cost": round(s.avg_cost, 4) if s else None,
                     "avg_tokens": round(s.avg_tokens) if s else None})
    picks = []
    for tool, role, complexity, risk in sorted({k[:4] for k in table}):
        if not can_pick(cfg, tool, role):
            continue
        model, reason = pick_now(table, stuck, cfg, tool, role, complexity, risk)
        cx = complexity if complexity in TIERS else m.default_complexity
        level = effort.pick(m.effort, role, cx, sensitive=risk == "sensitive") if tool == "claude" else None
        picks.append({"tool": tool, "role": role, "complexity": complexity, "risk": risk,
                      "model": model, "effort": level, "reason": reason,
                      "default": default_model(cfg, tool, role, cx, risk)})
    return {"rows": rows, "picks": picks, "learning": lc.enabled, "min_samples": lc.min_samples,
            "effort": effortstats.report(store, cfg, bug_ids, now)}


def report_text(rep: dict, role: str | None = None) -> str:
    rows = [r for r in rep["rows"] if not role or r["role"] == role]
    picks = [p for p in rep["picks"] if not role or p["role"] == role]
    if not rows:
        return "no data yet: model scores appear once agent runs have been judged" + (f" for role {role}" if role else "")
    out = []
    for ro in sorted({r["role"] for r in rows}):
        out.append(f"{ro}")
        out.append(f"  {'tool':<7} {'model':<10} {'cmplx':<7} {'risk':<10} {'runs':>7} {'success':>8} {'avg $':>7} {'avg tok':>9} {'no turns':>8}")
        for r in (x for x in rows if x["role"] == ro):
            runs = f"{r['judged']}/{r['total']}"
            rate = "-" if r["success_rate"] is None else _pct(r["success_rate"])
            cost = "-" if r["avg_cost"] is None else f"{r['avg_cost']:.2f}"
            tok = "-" if r["avg_tokens"] is None else str(r["avg_tokens"])
            out.append(f"  {r['tool']:<7} {r['model']:<10} {r['complexity'] or '-':<7} {r['risk'] or '-':<10} "
                       f"{runs:>7} {rate:>8} {cost:>7} {tok:>9} {r.get('out_of_turns', 0):>8}")
        for p in (x for x in picks if x["role"] == ro):
            out.append(f"  would pick now: {p['complexity'] or '-'}/{p['risk'] or '-'} → {p['model']} ({p['reason']})")
        out.append("")
    return "\n".join(out).rstrip()
