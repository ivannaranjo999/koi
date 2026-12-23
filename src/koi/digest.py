"""A plain-template digest of what happened and what comes next. Pure functions: no network, no AI."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field

from koi import needs, times
from koi.engine import active_statuses

MAX_ITEMS = 8
WEEK = dt.timedelta(days=7)


@dataclass
class Digest:
    project: str = ""
    since: str = ""  # ISO UTC
    now: str = ""  # ISO UTC
    merged: list[dict] = field(default_factory=list)  # {id, title}
    unreleased: int = 0
    cost: float = 0.0
    cost_by_role: list[dict] = field(default_factory=list)  # {role, runs, cost}
    needs_you: list[dict] = field(default_factory=list)  # {id, text, command}, what holds work first
    resume_at: str | None = None  # ISO UTC, only when in the future
    first: list[dict] = field(default_factory=list)  # {id, title}
    week_pct: float | None = None
    week_projected: float | None = None
    usage_known: bool = False
    routines: list[dict] = field(default_factory=list)  # {name, chip}: overdue, never ran or failing
    ideas: list[dict] = field(default_factory=list)  # {ticket, text}: ideas koi filed in the period


def _aware(s: str | None) -> dt.datetime | None:
    try:
        d = dt.datetime.fromisoformat(s) if s else None
    except ValueError:
        return None
    return d if d is None or d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def _local_updated(t) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(t.meta.get("updated", "")), "%Y-%m-%d %H:%M").astimezone()
    except ValueError:
        return None


def forecast(pct: float, resets: dt.datetime | None, now: dt.datetime) -> float | None:
    """Projected week usage at the reset, or None when it cannot be told."""
    if resets is None or pct <= 0:
        return None
    elapsed = WEEK - (resets - now)
    if elapsed <= dt.timedelta(0):
        return None
    return pct * WEEK.total_seconds() / elapsed.total_seconds()


def build(cfg, store, board, *, now: dt.datetime | None = None, usage=None, since: dt.datetime | None = None) -> Digest:
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    since = since or _aware(store.get("digest_last")) or now - dt.timedelta(hours=24)
    since = since.astimezone(dt.timezone.utc)
    d = Digest(project=cfg.name, since=since.isoformat(), now=now.isoformat())
    tickets = board.tickets()

    for t in tickets:
        if t.status == "done":
            u = _local_updated(t)
            if u and u > since:
                d.merged.append({"id": t.id, "title": t.title})
    try:
        d.unreleased = len(json.loads(store.get("unreleased_tickets") or "[]"))
    except (json.JSONDecodeError, TypeError):
        d.unreleased = 0

    d.cost = store.cost_since(since.isoformat())
    d.cost_by_role = [{"role": r["role"], "runs": r["runs"], "cost": float(r["cost"] or 0)}
                      for r in store.cost_by_role(since.isoformat())]

    d.needs_you = [{"id": n.ticket, "text": times.localize(n.text), "command": n.command}
                   for n in needs.items(cfg, store, tickets)]

    until = _aware(store.get("paused_until"))
    if until and until > now:
        d.resume_at = until.isoformat()
    done = {t.id for t in tickets if t.status == "done"}
    active = active_statuses(cfg.workflow)
    ready = [t for t in tickets if t.status in active and all(x in done for x in t.depends_on)]
    ready.sort(key=lambda t: (t.priority, t.number))
    d.first = [{"id": t.id, "title": t.title} for t in ready[:3]]

    if usage is not None:
        d.usage_known = True
        week = next((w for w in usage.weeks if w.pct > 0), None) or (usage.weeks[0] if usage.weeks else None)
        if week:
            d.week_pct = week.pct
            d.week_projected = forecast(week.pct, week.resets, now)
    d.routines = attention_routines(cfg, store, board, now)
    from koi import autoideas
    d.ideas = autoideas.filed_ideas(store, since.isoformat())
    return d


def attention_routines(cfg, store, board, now: dt.datetime) -> list[dict]:
    """Enabled routines that are overdue, never ran or fail. Empty when all is fine (or unreadable)."""
    from types import SimpleNamespace

    from koi import routines
    try:
        rows = routines.overview(SimpleNamespace(cfg=cfg, store=store, board=board), now)
    except Exception:  # noqa: BLE001  a digest never fails because of this
        return []
    return [{"name": r["name"], "chip": r["chip"]} for r in rows if r["chip"] in ("overdue", "never ran", "failing")]


def _short(s: str, n: int = 70) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 3] + "..."


def _items(rows: list[dict], key: str, cap: int = MAX_ITEMS, where: str = "") -> list[str]:
    out = [f"  {r['id']} {_short(r[key])}" + (f" -> {r['command']}" if r.get("command") else "") for r in rows[:cap]]
    if len(rows) > cap:
        out.append(f"  +{len(rows) - cap} more{where}")
    return out


def render(d: Digest) -> str:
    fmt = lambda s: dt.datetime.fromisoformat(s).astimezone().strftime("%Y-%m-%d %H:%M")
    L = [f"Digest for {d.project}, {fmt(d.since)} to {fmt(d.now)}"]
    L.append(f"Merged ({len(d.merged)}):" + ("" if d.merged else " nothing"))
    L += _items(d.merged, "title")
    L.append(f"Unreleased: {d.unreleased} ticket(s)")
    roles = ", ".join(f"{r['role']} ${r['cost']:.2f}" for r in d.cost_by_role[:4])
    L.append(f"Cost: ${d.cost:.2f}" + (f" ({roles})" if roles else ""))
    L.append(f"Needs you ({len(d.needs_you)}):" + ("" if d.needs_you else " nothing"))
    L += _items(d.needs_you, "text", 3, " (koi todo)")
    L.append("Next: " + (f"koi resumes {fmt(d.resume_at)}" if d.resume_at else "not waiting"))
    L.append("Runs first:" + ("" if d.first else " nothing"))
    L += _items(d.first, "title", 2)
    if not d.usage_known or d.week_pct is None:
        L.append("Usage: unknown")
    elif d.week_projected is None:
        L.append(f"Usage: week {d.week_pct:.0f}% used")
    else:
        note = " (limit hits first)" if d.week_projected > 100 else ""
        L.append(f"Usage: week {d.week_pct:.0f}% used, ~{d.week_projected:.0f}% by reset{note}")
    if d.routines:
        L.append(f"Routines needing attention ({len(d.routines)}):")
        L += [f"  {r['name']}: {r['chip']}" for r in d.routines[:MAX_ITEMS]]
    if d.ideas:
        L.append(f"Ideas filed ({len(d.ideas)}):")
        L += [f"  {i['ticket'] or '-'}: {_short(times.localize(i['text']))}" for i in d.ideas[:MAX_ITEMS]]
    return "\n".join(L)[:3400]
