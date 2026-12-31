"""Why a run got a stronger model, in words and in numbers. No AI, reads only the store and the ticket.

`cause` names the failures behind an escalation, `origin` finds the run a stage started from (a retry stays on that
model until `fixed_values.ESCALATE_AFTER` failures), `latest` lists the newest escalated run per role, `opus_causes` counts the
opus runs per cause."""

from __future__ import annotations

from koi.board import Ticket

# outcomes of runs in which the agent never did its work: they say nothing about where a stage started
_NOT_RUN = ("infra", "start_failed", "no_credential")
SMALL_FIX = "small fix:"  # how the reason of a cheap fix round starts (koi.fix_rounds)
EXPLORE = "explore:"  # how the reason of a run that tries a cheaper model starts (koi.modelstats)
CAUSES = ("escalation", "default", "learned", "fixed", "other")


def _n(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def _last(decisions: list[dict], choice: str) -> dict | None:
    return next((d for d in decisions if d["kind"] == "retry" and str(d["choice"]).startswith(choice)), None)


def _part(n: int, one: str, detail: str) -> str:
    return _n(n, one) + (f" ({'last: ' if n > 1 else ''}{detail})" if detail else "")


def _rejecter(d: dict | None) -> str:
    """`reviewer haiku, run 727`, `requested changes, reviewer haiku, run 616` or, without a run, the reason alone."""
    if d is None:
        return ""
    data = d["data"]
    why = str(data.get("why") or d["reason"])
    if not data.get("run"):
        return why
    who = f"{data.get('by')} {data.get('model') or ''}".strip()
    return ", ".join(x for x in ("" if why == "reviewer requested changes" else why, who, f"run {data['run']}") if x)


def cause(store, t: Ticket, rejections: int, attempts: int, replans: int) -> str:
    """`2 rejections (last: reviewer haiku, run 727)`: the failures that count for this role on this ticket."""
    ds = store.decisions(t.id, 200)
    parts = []
    if rejections:
        parts.append(_part(rejections, "rejection", _rejecter(_last(ds, "bounce"))))
    if attempts:
        d = _last(ds, "attempt")
        run = d["data"].get("run") if d else None
        parts.append(_part(attempts, "failed attempt", ", ".join(
            x for x in (str(t.meta.get("last_failure") or ""), f"run {run}" if run else "") if x)))
    if replans:
        parts.append(_n(replans, "re-plan"))
    return " and ".join(parts)


def last_replan(store, tid: str) -> str:
    """When the ticket was last planned again, "" if never: runs before it belong to the old plan."""
    d = _last(store.decisions(tid, 200), "replan")
    return d["ts"] if d else ""


def origin(store, t: Ticket, role: str, tool: str, complexity: str, risk: str, over_replans: bool = False) -> dict | None:
    """The run whose model a retry of this stage starts from: the newest one of the same role, tool, size and risk that was
    neither escalated, nor itself kept on an earlier model, nor a cheap fix round. Runs before the last re-plan do not count, except with `over_replans`."""
    row = store.db.execute(
        "SELECT id, model, COALESCE(model_reason, '') AS model_reason FROM runs WHERE ticket_id = ? AND role = ?"
        " AND COALESCE(tool, 'claude') = ? AND COALESCE(complexity, '') = ? AND COALESCE(risk, 'normal') = ?"
        " AND COALESCE(escalated, 0) = 0 AND COALESCE(model_reason, '') NOT LIKE 'kept on %'"
        f" AND COALESCE(model_reason, '') NOT LIKE '{SMALL_FIX}%'"
        f" AND COALESCE(outcome, '') NOT IN ({','.join('?' * len(_NOT_RUN))}) AND started_at > ?"
        " ORDER BY id DESC LIMIT 1",
        (t.id, role, tool, complexity, risk, *_NOT_RUN, "" if over_replans else last_replan(store, t.id))).fetchone()
    return dict(row) if row else None


def is_learned(reason: str) -> bool:
    return reason.startswith(("learned:", EXPLORE, "kept on "))  # a kept run repeats a learned choice


def run_cause(row) -> str:
    """One of CAUSES for a row of `runs`."""
    if row["escalated"]:
        return "escalation"
    reason = row["model_reason"] or ""
    if is_learned(reason):
        return "learned"
    return "default" if reason.startswith("default routing") else "fixed" if reason.startswith("fixed by") else "other"


def latest(rows) -> list[dict]:
    """The newest escalated run of each role in `rows` (ordered by id), newest first, with its stored reason.
    Runs from before the reason named the escalation are left out: their reason says something else."""
    by_role = {r["role"]: r for r in rows if r["escalated"] and (r["model_reason"] or "").startswith("escalated:")}
    return [{"role": r["role"], "ticket": r["ticket_id"], "run": r["id"], "model": r["model"], "reason": r["model_reason"]}
            for r in sorted(by_role.values(), key=lambda r: -r["id"])]


def opus_causes(rows) -> dict[str, dict]:
    """cause -> runs and cost of the opus runs in `rows`; causes without a run are left out."""
    out: dict[str, dict] = {}
    for r in rows:
        if "opus" in (r["model"] or ""):
            c = out.setdefault(run_cause(r), {"runs": 0, "cost": 0.0})
            c["runs"] += 1
            c["cost"] += float(r["cost_usd"] or 0)
    return {k: out[k] for k in CAUSES if k in out}
