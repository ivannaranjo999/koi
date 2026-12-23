"""How often the planner asks the human, and whether plans got better since it may ask (T-408). No AI, read-only.

Every planner run records one decision of kind `questions` (choice none, go or wait; see engine_parts/questions.py).
Bounces and re-plans are the decisions of kind `retry`. Used by `koi.overhead`."""

from __future__ import annotations

import datetime as dt

_ALL = 1_000_000


def _parse(ts: str | None) -> dt.datetime | None:
    try:
        d = dt.datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None
    return d.replace(tzinfo=dt.timezone.utc) if d is not None and d.tzinfo is None else d


def _planner_runs(store) -> dict[str, list[dt.datetime]]:
    """Ticket id -> when its planner runs with a usable result ended, oldest first."""
    out: dict[str, list[dt.datetime]] = {}
    for r in store.db.execute("SELECT ticket_id, ended_at FROM runs WHERE role = 'planner' "
                              "AND (status = 'finished' OR outcome = 'needs_human')").fetchall():
        end = _parse(r["ended_at"])
        if end is not None:
            out.setdefault(r["ticket_id"], []).append(end)
    return {tid: sorted(ends) for tid, ends in out.items()}


def _sides(store, asked: list[tuple[str, dt.datetime]]) -> tuple[set[str], set[str]]:
    """Planned tickets by their first plan: made before, or since, the first `questions` decision."""
    cut = min((ts for _, ts in asked), default=None)
    first: dict[str, dt.datetime] = {}
    for tid, ts in asked:
        first[tid] = min(ts, first.get(tid, ts))
    before: set[str] = set()
    after = set(first)
    for tid, ends in _planner_runs(store).items():
        if tid in first:
            # one run ends before its own decision is written; a second one is a plan from the time before
            if sum(e <= first[tid] for e in ends) > 1 and ends[0] < cut:
                before.add(tid)
        elif cut is None or ends[0] < cut:
            before.add(tid)
        else:
            after.add(tid)
    return before, after - before


def _averages(tickets: set[str], retries: list[dict]) -> dict:
    n = len(tickets)
    mine = [str(d["choice"]) for d in retries if d["ticket_id"] in tickets]
    return {"tickets": n, "bounces": round(sum(c.startswith("bounce") for c in mine) / n, 2) if n else None,
            "replans": round(sum(c == "replan" for c in mine) / n, 2) if n else None}


def report(store, since_iso: str | None = None) -> dict:
    """Plans, and how many asked or waited, in the period; bounces and re-plans per planned ticket over all time."""
    decisions = store.decisions(None, _ALL)
    since = _parse(since_iso)
    rows = [(d, ts) for d in decisions if d["kind"] == "questions" and (ts := _parse(d["ts"])) is not None]
    period = [d["choice"] for d, ts in rows if since is None or ts >= since]
    plans, waited = len(period), period.count("wait")
    asked = waited + period.count("go")
    before, after = _sides(store, [(d["ticket_id"], ts) for d, ts in rows])
    retries = [d for d in decisions if d["kind"] == "retry"]
    return {"plans": plans, "asked": asked, "waited": waited,
            "asked_share": round(asked / plans, 3) if plans else None,
            "waited_share": round(waited / plans, 3) if plans else None,
            "since": min(ts for _, ts in rows).isoformat() if rows else None,  # first plan that could ask
            "before": _averages(before, retries), "after": _averages(after, retries)}


def line(rep: dict) -> str:
    """One sentence for `koi cost --overhead`."""
    if not rep["since"]:
        return "Planner questions: no plans yet"

    def change(key: str) -> str:
        return " -> ".join("n/a" if rep[k][key] is None else f"{rep[k][key]:.1f}" for k in ("before", "after"))

    head = f"asked on {rep['asked']} of {rep['plans']} plans ({rep['waited']} waited)" if rep["plans"] \
        else "no plans in this period"
    return f"Planner questions: {head}; re-plans per ticket {change('replans')}, bounces {change('bounces')}"
