"""A plain-template digest of what happened and what comes next. Pure functions: no network, no AI."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field

from koi import glance, idea_skips, needs, pacing, pause as pause_mod, queue, times
from koi.engine import active_statuses
from koi.views import short_lines, status as status_view, usage as usage_view

MAX_ITEMS = 8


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
    week_line: float = 100  # koi stops at this used %
    usage_known: bool = False
    routines: list[dict] = field(default_factory=list)  # {name, chip}: overdue, never ran or failing
    ideas: list[dict] = field(default_factory=list)  # {ticket, text}: ideas koi filed in the period
    ideas_skipped: str = ""  # sentence with the count of ideas not filed in the period
    alive: bool = True
    paused: dict | None = None  # `pause.pause_state`
    speed: dict = field(default_factory=lambda: {"text": glance.headline("no_work", 0), "running": 0})  # `status.speed_of`
    failed: int = 0  # tickets held because their runs failed
    windows: list[dict] = field(default_factory=list)  # rows of `budget.windows_info`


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


def build(cfg, store, board, *, now: dt.datetime | None = None, usage=None, since: dt.datetime | None = None,
          alive: bool = True, gate_info=None, facts=None, others: list | tuple = ()) -> Digest:
    """`gate_info`, `facts`: of the running koi; `others`: queue snapshots of its other projects (as `koi status`)."""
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

    mine = needs.items(cfg, store, tickets)
    d.needs_you = [{"id": n.ticket, "item": n.id, "text": times.localize(n.text),
                    "command": n.command} for n in mine]
    by_id = {t.id: t for t in tickets}
    d.failed = sum(n.kind == "hold" and needs.gave_up(by_id[n.ticket], n.raw["reason"])
                   for n in mine)
    d.alive, d.paused = alive, pause_mod.pause_state(store, now)
    d.speed = status_view.speed_of(cfg, [queue.load(store), *others], gate_info, facts, d.paused)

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
        d.windows = usage_view.windows(usage, cfg, now)
        week = next((w for w in usage.weeks if w.pct > 0), None) or (usage.weeks[0] if usage.weeks else None)
        if week:
            d.week_pct = week.pct
            d.week_projected, d.week_line = pacing.forecast("week", week, now), pacing.stop_line(cfg.billing)
    d.routines = attention_routines(cfg, store, board, now)
    from koi import autoideas
    d.ideas = autoideas.filed_ideas(store, since.isoformat())
    d.ideas_skipped = idea_skips.since(store, since)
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


def _short(s: str, n: int = short_lines.LINE) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 3] + "..."


def _titles(rows: list[dict], cap: int = MAX_ITEMS) -> list[str]:
    return short_lines.capped([[f"  {r['id']} {_short(r['title'], short_lines.LINE - len(r['id']) - 3)}"] for r in rows], cap=cap)


def _asks(rows: list[dict], unicode: bool) -> list[str]:
    out, arrow = [], "→" if unicode else "->"
    for r in rows:
        head = f"{short_lines.mark('you', unicode)} {' '.join(x for x in (r['id'], r.get('item')) if x)} "
        lines = [head + _short(r["text"], short_lines.LINE - len(head))]
        if r.get("command"):
            lines.append(f"{arrow} {r['command']}")
        out.append(lines)
    return short_lines.capped(out, "koi get todo", cap=3)


def _week(d: Digest) -> list[str]:
    """The usage windows with their state, then the week forecast."""
    if not d.usage_known or d.week_pct is None:
        return [glance.cause_word("unknown_usage")]
    states = [f"{w['name']} {w['pct']:.0f}% {w['state']}" for w in d.windows] or [f"week {d.week_pct:.0f}%"]
    out = [" · ".join(states)]
    if d.week_projected is not None:
        note = f", {d.week_line:.0f}% line hits first" if d.week_projected > d.week_line else ""
        out.append(f"week ~{d.week_projected:.0f}% by reset{note}")
    return out


def render(d: Digest, unicode: bool = True) -> str:
    """Short lines, the fact first (docs/glance-more.md). An empty section is left out; "needs you" always shows."""
    fmt = lambda s: dt.datetime.fromisoformat(s).astimezone().strftime("%m-%d %H:%M")  # noqa: E731
    L = short_lines.header(d.project, d.alive, d.paused, d.speed, len(d.needs_you), unicode)
    L += short_lines.flow([f"done {len(d.merged)}", f"failed {d.failed}", f"${d.cost:.2f}"], unicode)
    L += short_lines.flow([w for line in _week(d) for w in line.split(" · ")], unicode)
    L += _asks(d.needs_you, unicode)
    L.append(f"since {fmt(d.since)}, until {fmt(d.now)}")
    if d.resume_at:
        L.append(f"koi resumes {fmt(d.resume_at)}")
    if d.merged:
        L.append("merged:")
        L += _titles(d.merged)
    if d.unreleased:
        L.append(f"unreleased {d.unreleased}")
    if d.cost_by_role:
        L.append("cost by role:")
        L += ["  " + x for x in short_lines.flow([f"{r['role']} ${r['cost']:.2f}" for r in d.cost_by_role[:4]], unicode)]
    if d.first:
        L.append("runs first:")
        L += _titles(d.first, 2)
    if d.routines:
        L.append(f"routines to check {len(d.routines)}:")
        L += short_lines.capped([[f"  {r['name']}: {r['chip']}"] for r in d.routines], cap=MAX_ITEMS)
    if d.ideas:
        L.append(f"ideas filed {len(d.ideas)}:")
        L += short_lines.capped([[f"  {i['ticket'] or '-'}: {_short(times.localize(i['text']))}"] for i in d.ideas],
                         cap=MAX_ITEMS)
    if d.ideas_skipped:
        L.append(d.ideas_skipped)
    text = "\n".join(L)[:3400]
    return text if unicode else text.replace(" · ", ", ")
