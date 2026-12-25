"""Does a thinking effort level pay off (T-393)? Success, sent-back runs, cost and tokens per level, no AI.

Levels are compared with `default` for the same role, size, risk and model only. koi suggests, a person decides."""

from __future__ import annotations

import datetime as dt

from koi import effort

DAYS = 90  # older runs say little about today's prompts and models


def rows(store, bug_ids: set[str] = frozenset(), now: dt.datetime | None = None) -> list[dict]:
    """One row per (role, size, risk, model, effort). Only Claude's own first tries count, like modelstats.scores:
    no fallback, escalated or out-of-turns runs. Claude runs from before T-393 ran at the default level."""
    now = now or dt.datetime.now(dt.timezone.utc)
    acc: dict[tuple, dict] = {}
    for r in store.db.execute(
            "SELECT ticket_id, role, COALESCE(complexity, '') AS complexity, COALESCE(risk, 'normal') AS risk, model,"
            " COALESCE(effort, 'default') AS effort, quality, status, COALESCE(cost_usd, 0) AS cost,"
            " COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) + COALESCE(cache_read_tokens, 0) AS tokens"
            " FROM runs WHERE COALESCE(tool, 'claude') = 'claude' AND model IS NOT NULL AND status != 'running'"
            " AND COALESCE(outcome, '') NOT IN ('max_turns', 'max_turns_continue') AND fallback IS NULL"
            " AND COALESCE(escalated, 0) = 0 AND started_at >= ?", ((now - dt.timedelta(days=DAYS)).isoformat(),)):
        size = effort.row_key(r["role"], r["complexity"], r["ticket_id"] in bug_ids)
        a = acc.setdefault((r["role"], size, r["risk"], r["model"], r["effort"]),
                           {"total": 0, "judged": 0, "good": 0, "sent_back": 0, "cost": 0.0, "tokens": 0})
        a["total"] += 1
        if r["quality"] is None:
            continue
        a["judged"] += 1
        a["good"] += r["quality"]
        a["sent_back"] += r["status"] == "finished" and not r["quality"]  # it ended well, then a later stage refused it
        a["cost"] += r["cost"]
        a["tokens"] += r["tokens"]
    out = []
    for key in sorted(acc, key=lambda k: (*k[:4], effort.LEVELS.index(k[4]) if k[4] in effort.LEVELS else 99)):
        a, n = acc[key], acc[key]["judged"]
        out.append({**dict(zip(("role", "size", "risk", "model", "effort"), key)), "total": a["total"], "judged": n,
                    "sent_back": a["sent_back"], "success_rate": round(a["good"] / n, 4) if n else None,
                    "avg_cost": round(a["cost"] / n, 4) if n else None,
                    "avg_tokens": round(a["tokens"] / n) if n else None})
    return out


def suggestions(stats: list[dict], table: dict[str, dict[str, str]], min_samples: int, max_worse: float) -> list[dict]:
    """Levels in use that do not pay for themselves: a raised one that is not clearly better than the default and
    costs more tokens, a lowered one that is clearly worse. Both sides need `min_samples` judged runs."""
    base = {(r["role"], r["size"], r["risk"], r["model"]): r for r in stats if r["effort"] == effort.DEFAULT}
    out = []
    for r in stats:
        d = base.get((r["role"], r["size"], r["risk"], r["model"]))
        if d is None or r is d or min(r["judged"], d["judged"]) < max(1, min_samples) \
                or table.get(r["role"], {}).get(r["size"]) != r["effort"]:
            continue
        gain = r["success_rate"] - d["success_rate"]
        if r["effort"] in effort.RAISED:
            if gain > max_worse + 1e-9 or r["avg_tokens"] <= d["avg_tokens"]:
                continue
            verdict = "does not pay off"
        elif gain < -max_worse - 1e-9:
            verdict = "costs quality"
        else:
            continue
        key = f"models.effort.{r['role']}.{r['size']}"
        out.append({"key": key, "value": effort.DEFAULT, "reason":
                    f"{r['effort']} effort {verdict} for {r['role']} on {r['model']} ({r['size']}, {r['risk']} risk): "
                    f"{r['success_rate']:.0%} success and {r['avg_tokens']} tokens per run, "
                    f"default {d['success_rate']:.0%} and {d['avg_tokens']} (n={r['judged']} and {d['judged']})"})
    return out


def report(store, cfg, bug_ids: set[str] = frozenset(), now: dt.datetime | None = None) -> dict:
    stats, lc = rows(store, bug_ids, now), cfg.models.learning
    return {"rows": stats, "suggestions": suggestions(stats, cfg.models.effort, lc.min_samples, lc.max_worse)}
