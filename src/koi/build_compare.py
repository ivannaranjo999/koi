"""Medium builds started on the medium against the strongest tier, by the cost of the whole ticket (no AI): every run of
it, reverts and the bugs it caused later. koi reports, the person decides: nothing here changes a setting."""

from __future__ import annotations

import datetime as dt
from collections import Counter

from koi import damage_report, fixed_values
from koi.config_models import TIERS
from koi.engine_parts.common import INFRA_OUTCOMES

DAYS = 30  # the period of a tool without an `explore:` run
HINT_BELOW = 20  # merged tickets in the smaller group: fewer are only a first hint
COMMAND = "koi set config models.quality_bias balanced"  # only `quality` starts medium builds on the strongest tier
_ROLES = ("builder", "programmer")  # old runs: a role koi had until T-556


def _builds(store) -> dict[str, list]:
    """Ticket -> its builder runs that did real work, oldest first."""
    marks = ",".join("?" * len(_ROLES))
    out: dict[str, list] = {}
    for r in store.db.execute(
            "SELECT ticket_id, COALESCE(tool, 'claude') AS tool, model, complexity, COALESCE(risk, 'normal') AS risk,"
            " COALESCE(model_reason, '') AS reason, COALESCE(fallback, 0) AS fallback, COALESCE(escalated, 0) AS escalated,"
            " COALESCE(outcome, '') AS outcome, quality, cost_usd, started_at"
            f" FROM runs WHERE role IN ({marks}) ORDER BY id",
            _ROLES):
        if r["outcome"] not in INFRA_OUTCOMES:
            out.setdefault(r["ticket_id"], []).append(r)
    return out


def _counts(run, cfg) -> bool:
    """A free choice between the two tiers: medium size as known at the start, normal risk, no fallback, escalated or
    fixed model."""
    size = run["complexity"] if run["complexity"] in TIERS else fixed_values.DEFAULT_COMPLEXITY
    return (size == "medium" and run["risk"] == "normal" and not run["fallback"] and not run["escalated"]
            and not run["reason"].startswith("fixed by"))


def _group(tier: str, model: str, members: list, builds: dict, merged: set, reverts: Counter | None, bugs: dict, store) -> dict:
    """The numbers of one model. Averages are over its merged tickets; None = not known."""
    done = [t for t in members if t.id in merged]
    n = len(done)
    judged = [q for t in done if (q := builds[t.id][0]["quality"]) is not None]
    own = [b for t in done for b in bugs.get(t.id, [])]
    # a tool that reports no cost leaves 0: the reviews alone are not the cost of the ticket
    priced = any(builds[t.id][0]["cost_usd"] for t in done)
    cost = sum(store.cost_for_ticket(t.id) for t in done) / n if priced else None
    bug_cost = sum(store.cost_for_ticket(b) for b in own) / n if n else None
    return {"tier": tier, "model": model, "merged": n,
            "open": sum(t.id not in merged and t.status != "dropped" for t in members),
            "dropped": sum(t.id not in merged and t.status == "dropped" for t in members),
            "judged": len(judged), "accepted_first": sum(judged) / len(judged) if judged else None,
            "runs_per_ticket": sum(len(builds[t.id]) for t in done) / n if n else None,
            "avg_cost": cost, "reverts": None if reverts is None else sum(reverts[t.id] for t in done),
            "bugs": len(own), "avg_bug_cost": bug_cost, "avg_total": None if cost is None else cost + bug_cost}


def _pct(v: float) -> str:
    return f"{v * 100:.0f}%"


def _accepted(low: dict, top: dict) -> str:
    a, b = low["accepted_first"], top["accepted_first"]
    if a is None or b is None:
        return "How often the first check accepts them is not known."
    word = "as often" if _pct(a) == _pct(b) else "more often" if a > b else "less often"
    return f"The first check accepts it {word} ({_pct(a)} against {_pct(b)})."


def _result(tool: str, low: dict, top: dict, need: int, routed: str) -> tuple[bool, str, str | None]:
    """(both groups have enough merged tickets, the result in words, the command it names or None)."""
    head = f"Medium builds with {tool}:"
    missing = [f"{g['model']} {need - g['merged']} more" for g in (low, top) if g["merged"] < need]
    if missing:
        return False, f"{head} too few merged tickets to compare, still needed: {', '.join(missing)}.", None
    if low["avg_total"] is None or top["avg_total"] is None:
        return True, f"{head} koi cannot compare {low['model']} and {top['model']}, the cost of the runs is not known.", None
    a, b = round(low["avg_total"], 2), round(top["avg_total"], 2)
    sums = f"${a:.2f} against ${b:.2f}, with repeat runs, reviews and later bugs"
    cost = "as much as" if a == b else f"${abs(a - b):.2f} {'less' if a < b else 'more'} than"
    text = (f"{head} a ticket started on {low['model']} costs {cost} one started on {top['model']} ({sums})."
            f" {_accepted(low, top)}")
    if low["merged"] < HINT_BELOW or top["merged"] < HINT_BELOW:
        text += f" This is a first hint from {low['merged']} and {top['merged']} tickets."
    if a < b and routed == top["tier"]:
        return True, f"{text} koi does not switch by itself. To use the medium tier:", COMMAND
    if routed == (low if a < b else top)["tier"] or a == b:
        return True, f"{text} Keep the current setting.", None
    return True, f"{text} koi does not switch by itself.", None


def report(cfg, store, tickets, now: dt.datetime | None = None) -> list[dict]:
    """One entry per tool with a medium and a strongest model and at least one such ticket. A ticket belongs to the
    model of its first builder run that did real work, whatever fixed it later. Left out: split tickets, bugs that were
    none, and tickets that are done without a recorded merge."""
    now = now or dt.datetime.now(dt.timezone.utc)
    builds = _builds(store)
    merged = damage_report.merged_ids(store, tickets)
    parents = {str(t.meta.get("parent") or "") for t in tickets}
    first = {t.id: (t, builds[t.id][0]) for t in tickets
             if t.id in builds and _counts(builds[t.id][0], cfg) and t.status != "split"
             and t.meta.get("resolution") != "not_a_bug" and (t.id in merged or t.id not in parents and t.status != "done")}
    if not first:
        return []
    found, known = damage_report.late(cfg, store, tickets)
    reverts = Counter(tid for tid, kind, _, _ in found if kind == "revert") if known else None
    bugs: dict[str, list[str]] = {}
    for tid, kind, bug, _ in found:
        if kind == "bug":
            bugs.setdefault(tid, []).append(bug)
    out = []
    for tool in sorted({r["tool"] for _, r in first.values()}):
        low, top = cfg.models.names(tool)[1:]
        if not low or not top or low == top:
            continue
        explored = min((r["started_at"] for runs in builds.values() for r in runs if r["tool"] == tool
                        and r["model"] == low and r["reason"].startswith("explore:") and _counts(r, cfg)), default=None)
        since = explored or (now - dt.timedelta(days=DAYS)).isoformat(timespec="seconds")
        mine = [(t, r["model"]) for t, r in first.values()
                if r["tool"] == tool and r["model"] in (low, top) and r["started_at"] >= since]
        if not mine:
            continue
        groups = [_group(tier, model, [t for t, m in mine if m == model], builds, merged, reverts, bugs, store)
                  for tier, model in ((TIERS[1], low), (TIERS[2], top))]
        enough, result, command = _result(tool, *groups, fixed_values.LEARN_MIN_SAMPLES,
                                          TIERS[cfg.models.start_tier("builder", "medium", "normal")])
        out.append({"tool": tool, "since": since, "explored": explored is not None, "groups": groups,
                    "enough": enough, "result": result, "command": command})
    return out
