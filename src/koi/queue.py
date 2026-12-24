"""The queue reason contract (T-329): why a ticket is not started now, and the per-tick queue snapshot.

Pure, stdlib only, no AI. Every rule that orders, holds, skips or limits a start records a `Reason` for the
tick it applies (`Engine._hold`); the engine then builds `snapshot(...)` and saves it under store key `queue`.
See docs/queue.md."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from koi import activities, glance, limit_reasons, reason

BLOCKS = ("start", "merge", "release")

# The scheduler sort key, best first. Each part is smaller = earlier (see `sort_tuple`).
SORT_PARTS = ("bug", "priority", "depth", "overlap", "number")


@dataclass
class Reason:
    code: str
    text: str
    tickets: list[str] = field(default_factory=list)  # empty = global (holds every ticket)
    blocks: str = "start"
    clears_when: str = ""
    stage: str | None = None  # workflow status this reason holds the flow before (pipeline gate icon)
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        info_ = info(self.code)
        return {"code": self.code, "title": info_.title, "group": info_.group, "icon": info_.icon,
                "text": self.text, "short": glance.word(self.code, self), "tickets": list(self.tickets),
                "blocks": self.blocks, "clears_when": self.clears_when, "stage": self.stage, "data": dict(self.data)}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Reason":
        return cls(code=str(d.get("code") or ""), text=str(d.get("text") or ""),
                   tickets=[str(x) for x in d.get("tickets") or []], blocks=str(d.get("blocks") or "start"),
                   clears_when=str(d.get("clears_when") or ""), stage=d.get("stage"),
                   data=dict(d.get("data") or {}))


@dataclass(frozen=True)
class CodeInfo:
    title: str
    group: str
    icon: str


# Optional decoration for known codes; an unknown code gets a generic entry, never an error.
CODES: dict[str, CodeInfo] = {
    "paused": CodeInfo("Paused", "pause", "⏸"),
    "docker_gate": CodeInfo("Docker unavailable", "gate", "🐳"),
    "usage_gate": CodeInfo("Paused for usage", "gate", "⏳"),
    "tool_gate": CodeInfo("Tool budget reached", "gate", "⏳"),
    "agents_total": CodeInfo("All agents busy (all projects)", "capacity", "👥"),
    "no_slot": CodeInfo("No free agent slot", "capacity", "👥"),
    "usage_slow": CodeInfo("Slowed by usage", "budget", "⏳"),
    "mcp_wait": CodeInfo("Waiting for an MCP server", "gate", "🔌"),
    "start_retry": CodeInfo("Start will be retried", "other", "•"),
    "role_limit": CodeInfo("Role limit reached", "capacity", "👥"),
    "resolver_reserved": CodeInfo("Slot kept for the conflict resolver", "capacity", "🔧"),
    "wip_full": CodeInfo("Too many tickets in Merging", "wip", "🚧"),
    "depends_on": CodeInfo("Waiting for another ticket", "dependency", "🔗"),
    "plan_ahead": CodeInfo("Enough tickets planned ahead", "wip", "📋"),
    "same_files": CodeInfo("Same-file cap", "files", "📄"),
    "pingpong": CodeInfo("Files of a conflicting pair", "files", "📄"),
    "image_rebuild": CodeInfo("Agent image rebuilding", "gate", "🐳"),
    "ticket_budget": CodeInfo("Ticket budget used up", "budget", "💰"),
    "check_running": CodeInfo("Full check running", "check", "🧪"),
    "check_slot": CodeInfo("No free check slot", "check", "🧪"),
    "check_waiting": CodeInfo("Waiting for its full check", "check", "🧪"),
    "check_retry": CodeInfo("Full check will be retried", "check", "🧪"),
    "check_lane": CodeInfo("Full check waits for the same files", "check", "🧪"),
    "no_role": CodeInfo("No agent for this stage", "other", "•"),
    "merge_lane": CodeInfo("One merge lands at a time", "merge", "🔀"),
    "merge_check": CodeInfo("Merge is being verified", "merge", "🧪"),
    "parked_resolver": CodeInfo("Waiting for the conflict resolver", "merge", "🔧"),
    "ships_with": CodeInfo("Waits for its ships_with partners", "merge", "🔗"),
    "approval": CodeInfo("Waits for your OK", "status", "✋"),
    "auto_merge_off": CodeInfo("Needs you to merge", "merge", "✋"),
    "merge_retry": CodeInfo("Merge will be retried", "merge", "🔀"),
    "no_branch": CodeInfo("Branch is missing", "merge", "⚠"),
    "release_wait": CodeInfo("Release is waiting", "release", "🚀"),
    "release_failed": CodeInfo("Last release attempt failed", "release", "🚀"),
    "release_merge_in_flight": CodeInfo("Release waits for a merge", "release", "🚀"),
}


def info(code: str) -> CodeInfo:
    """Decoration of a code; unknown codes (and `status:<status>`) get a generic entry. Never raises."""
    if code in CODES:
        return CODES[code]
    if code.startswith("status:"):
        return CodeInfo(code.split(":", 1)[1].replace("_", " ").capitalize(), "status", "✋")
    return CodeInfo(code, "other", "•")


class TickReasons:
    """The reasons recorded during one tick. Duplicates (same code, tickets, blocks) are kept once."""

    def __init__(self) -> None:
        self._items: list[Reason] = []
        self._seen: set[tuple] = set()

    def add(self, code: str, text: str, tickets: list[str] | None = None, blocks: str = "start",
            clears_when: str = "", stage: str | None = None, data: dict | None = None) -> Reason:
        tickets = list(tickets or [])
        key = (code, tuple(tickets), blocks)
        if key in self._seen:
            return next(r for r in self._items if (r.code, tuple(r.tickets), r.blocks) == key)
        r = Reason(code, text, tickets, blocks, clears_when, stage, dict(data or {}))
        self._seen.add(key)
        self._items.append(r)
        return r

    def for_ticket(self, tid: str) -> list[Reason]:
        """Own reasons first, then the global ones."""
        return [r for r in self._items if tid in r.tickets] + self.global_()

    def global_(self) -> list[Reason]:
        """Reasons that hold every ticket's start (merge/release reasons without a ticket are not among them)."""
        return [r for r in self._items if not r.tickets and r.blocks == "start"]

    def release(self) -> list[Reason]:
        return [r for r in self._items if r.blocks == "release"]

    def all(self) -> list[Reason]:
        return list(self._items)

    def remove(self, r: Reason) -> None:
        """Take back a reason that turned out not to be what holds its tickets."""
        self._items.remove(r)
        self._seen.discard((r.code, tuple(r.tickets), r.blocks))

    def clear(self) -> None:
        self._items.clear()
        self._seen.clear()


def sort_value(part: str, key: dict[str, Any]) -> Any:
    """The comparable value of one named sort-key part (smaller starts first)."""
    v = key.get(part)
    if part == "bug":
        return 0 if v else 1
    if part == "depth":
        return -int(v or 0)
    if part == "overlap":
        return 1 if v else 0
    return v if v is not None else 0


def sort_tuple(key: dict[str, Any]) -> tuple:
    """The scheduler's sort key: bug fixes first, priority (1 before 5), closer to done, no overlap, number."""
    return tuple(sort_value(p, key) for p in SORT_PARTS)


def rank_tags(key: dict[str, Any]) -> list[str]:
    """Short why-tags from the named sort-key parts."""
    tags = []
    if key.get("bug"):
        tags.append("bug")
    if key.get("priority") is not None:
        tags.append(f"P{key['priority']}")
    if int(key.get("depth") or 0) > 0:
        tags.append("closer to done")
    if "overlap" in key and not key["overlap"]:
        tags.append("no overlap")
    if key.get("older"):
        tags.append("older")
    return tags


def lost_to(entry: dict[str, Any], above: dict[str, Any] | None) -> dict[str, Any] | None:
    """The first sort-key part where `entry` lost to the entry ranked right above it, else None."""
    if not above:
        return None
    mine, theirs = entry.get("key") or {}, above.get("key") or {}
    for part in SORT_PARTS:
        if sort_value(part, mine) > sort_value(part, theirs):
            return {"ticket": above.get("id"), "part": part, "mine": mine.get(part), "theirs": theirs.get(part)}
    return None


def _entry(t, ranked_by_id, reasons, above) -> dict[str, Any]:
    r = ranked_by_id.get(t.id)
    key = dict(r["key"]) if r else {}
    e = {"id": t.id, "title": t.title, "status": t.status, "role": r.get("role") if r else None,
         "rank": r["rank"] if r else None, "tags": rank_tags(key) if key else [], "key": key,
         "lost_to": lost_to({"key": key}, above) if key and above else None,
         "reasons": [x.to_dict() for x in reasons.for_ticket(t.id)]}
    return e


def _running_rows(by_id: dict, rows: list[dict], reasons_of) -> list[dict[str, Any]]:
    """The `running` entries of `activities.row` dicts. `id` is the ticket, or the name of work without a ticket."""
    out = []
    for r in rows:
        tid = r.get("ticket_id")
        t, ai = by_id.get(tid), activities.is_ai(r)
        kind = r.get("role")
        out.append({"id": tid or r.get("name"), "ticket": tid, "title": t.title if t else "",
                    "status": t.status if t else "", "role": kind, "doing": r.get("doing") or activities.doing(str(kind)),
                    "label": None if ai else activities.label(r), "ai": ai, "activity": r.get("key"), "model": r.get("model") or "no AI", "since": r.get("since"),
                    "rank": None, "tags": [], "key": {}, "lost_to": None, "reasons": reasons_of(tid) if tid else []})
    return out


def with_running(snap: dict[str, Any], by_id: dict, rows: list[dict]) -> dict[str, Any]:
    """`snap` with another list of running activities; a ticket that runs now leaves NEXT and WAITING."""
    ids = {r["ticket_id"] for r in rows if r.get("ticket_id")}
    groups = [{**g, "entries": [e for e in g["entries"] if e["id"] not in ids]} for g in snap.get("waiting") or []]
    return {**snap, "running": _running_rows(by_id, rows, lambda tid: []),
            "now": {**(snap.get("now") or {}), "agents_used": activities.agents(rows), "work": activities.work(rows)},
            "next": [e for e in snap.get("next") or [] if e["id"] not in ids],
            "waiting": [g for g in groups if g["entries"]]}


def snapshot(tickets, active_runs, reasons: TickReasons, ranked: list[dict], now: str,
             limits: dict[str, Any]) -> dict[str, Any]:
    """The queue as one JSON-able dict. `tickets`: Ticket objects; `active_runs`: every running
    activity (`activities.row`, with and without AI); `ranked`: [{id, rank, key, role}]
    best first; `limits`: {agents_max, changes_at, statuses (workflow order), active (statuses koi dispatches
    from), started (ids started this tick)}."""
    by_id = {t.id: t for t in tickets}
    ranked_by_id = {r["id"]: r for r in ranked}
    above_of = {r["id"]: (ranked[i - 1] if i else None) for i, r in enumerate(ranked)}
    running_ids = {r["ticket_id"] for r in active_runs}
    started = set(limits.get("started") or ())
    hidden = ("done", "dropped", "split")
    live = [t for t in tickets if t.status not in hidden]

    running = _running_rows(by_id, active_runs, lambda tid: [x.to_dict() for x in reasons.for_ticket(tid)])
    nxt, waiting_by_code, unexplained = [], {}, []
    active = set(limits.get("active") or ())
    for t in sorted(live, key=lambda t: (ranked_by_id.get(t.id, {}).get("rank", 10**9), t.number)):
        if t.id in running_ids:
            continue
        own = reasons.for_ticket(t.id)
        e = _entry(t, ranked_by_id, reasons, above_of.get(t.id))
        no_merge_reason = t.status == "ready_to_merge" and not any(r.blocks == "merge" for r in own)
        if own:
            waiting_by_code.setdefault(own[0].code, []).append(e)
            if no_merge_reason:
                unexplained.append(t.id)
        elif t.id not in started:
            if t.id in ranked_by_id:  # a candidate nothing held back; if it did not start, that is unexplained
                nxt.append(e)
            if t.status in active or no_merge_reason:
                unexplained.append(t.id)
    waiting = [{"code": c, "title": info(c).title, "group": info(c).group, "icon": info(c).icon, "entries": es,
                "summary": _limit_text(c, es), "word": glance.word(c)} for c, es in waiting_by_code.items()]
    stages = []
    for s in limits.get("statuses") or []:
        gates, seen = [], set()
        for r in reasons.all():
            if r.stage == s and r.code not in seen:
                seen.add(r.code)
                gates.append(r.to_dict())
        stages.append({"status": s, "count": sum(1 for t in live if t.status == s), "gates": gates})
    top = reasons.global_()
    if not top:
        top = [r for r in reasons.all() if r.code in ("no_slot", "agents_total")][:1]
    used, mx = activities.agents(active_runs), limits.get("agents_max")
    slots = limits.get("slots_used", used)  # a command stage is no agent, but it takes a slot
    held = limit_reasons.held(top if top else reasons.all()) if top or mx is None or slots < mx else []
    limit, main = top[0].to_dict() if top else None, limit_reasons.summary(held)
    if main:  # T-377: `text` is the short headline of koi status, `detail` keeps the numbers and the setting
        limit = limit or {**Reason(main["code"], main["text"]).to_dict(), "data": {"settings": main["settings"]}}
        n, cap = slots, mx
        if main["code"] in ("no_slot", "agents_total"):  # these count their own scope (all projects of one budget)
            n, cap = limit["data"].get("used", used), limit["data"].get("limit", mx)
        limit = {**limit, "text": reason.limit(main, n, cap), "detail": limit["text"]}
    return {"ts": now,
            "now": {"agents_used": used, "agents_max": mx, "work": activities.work(active_runs), "limit": limit, "changes_at": limits.get("changes_at")},
            "stages": stages, "running": running, "next": nxt, "waiting": waiting, "unexplained": unexplained,
            "release": [r.to_dict() for r in reasons.release()]}


def _limit_text(code: str, entries: list[dict]) -> str | None:
    """The limit behind a waiting group with its numbers and setting; None for a code that is no numbered limit."""
    own = [Reason.from_dict(r) for e in entries for r in e["reasons"] if r["code"] == code]
    if not own or any(r.data.get("limit") is None for r in own):
        return None
    return limit_reasons.summary(limit_reasons.held(own))["text"]


def load(store) -> dict[str, Any] | None:
    """The saved queue snapshot (store key `queue`); None when missing or not a JSON object."""
    import json

    try:
        snap = json.loads(store.get("queue") or "")
    except (ValueError, TypeError):
        return None
    return snap if isinstance(snap, dict) and snap else None


def _g(d: Any, key: str, default: Any = None) -> Any:
    return d.get(key, default) if isinstance(d, dict) else default


def entry(snap: dict[str, Any] | None, tid: str) -> tuple[str, dict[str, Any]]:
    """Where the snapshot has a ticket: ("running" | "next" | "waiting", its entry); ("", {}) when nowhere."""
    waiting = [e for g in _g(snap, "waiting") or [] for e in _g(g, "entries") or []]
    for place, rows in (("running", _g(snap, "running") or []), ("next", _g(snap, "next") or []), ("waiting", waiting)):
        for e in rows:
            if _g(e, "id") == tid:
                return place, e
    return "", {}


def global_reason(snap: dict[str, Any] | None) -> dict[str, Any] | None:
    """The reason that holds every ticket now (a pause, no Docker), with its full sentence; None without one."""
    limit = _g(_g(snap, "now"), "limit")
    code = str(_g(limit, "code") or "")
    if info(code).group not in ("pause", "gate") or _g(limit, "tickets"):
        return None
    return {**limit, "text": _g(limit, "detail") or _g(limit, "text") or ""}


def _line_row(e: Any) -> tuple:
    """One MERGE QUEUE row; tickets it waits for lead when its text does not name them."""
    import re

    from koi.textfmt import plain

    text = plain(str(_g(e, "text") or "-"))
    ids = [str(i) for i in _g(e, "blocked_by", []) or [] if not re.search(rf"{re.escape(str(i))}\b", text)]
    return (_g(e, "pos", "-"), _g(e, "id"), str(_g(e, "stage") or "-").replace("_", " "),
            f"{', '.join(ids)}; {text}" if ids else text)


def render_text(snap: dict[str, Any]) -> str:
    """The snapshot for `koi ls --queue`: an Agents/Stages header, then RUNNING, MERGE QUEUE, NEXT and WAITING
    tables (T-383, T-446)."""
    from koi.textfmt import kv, plain, section, table, when

    now = _g(snap, "now", {}) or {}
    used, mx = _g(now, "agents_used", 0), _g(now, "agents_max")
    agents = f"{used} of {mx}" if mx is not None else f"{used}"
    limit = _g(now, "limit")
    changes = when(now["changes_at"]) if _g(now, "changes_at") else None
    if limit:  # T-377: the short headline, as in koi status; it names the agents itself when it is no pause
        why = plain(str(_g(limit, "text") or _g(limit, "code") or "a limit"))
        if re.match(r"\d+ of \d+ agents", why):
            agents = why
        elif why.endswith("."):
            agents += f". {why}"
        else:  # no headline (e.g. a snapshot saved by an older koi): the cause without its numbers
            why = why.split(" (")[0].split(":")[0]
            agents += f", {why[0].lower()}{why[1:]}"
            if changes:  # a time ("until 2026-12-22 19:00") or a sentence ("when T-1 finishes")
                agents += f", until {changes}" if changes[:1].isdigit() else f", {changes}"
        changes = None
    if others := activities.work_text(_g(now, "work")):  # right after the count: "2 of 2 agents, 1 check: ..."
        agents = re.sub(r"^\d+( of \d+)?( agents)?", lambda m: f"{m[0]}, {others}", agents)
    stages = ", ".join(f"{str(_g(s, 'status', '')).replace('_', ' ')} {_g(s, 'count', 0)}"
                       for s in _g(snap, "stages", []) or [])
    out = [kv([("Agents", agents), ("Stages", stages or None),
               ("Changes", changes)])]

    run = _g(snap, "running", []) or []
    out.append(section("Running", table(["ID", "KIND", "MODEL", "SINCE"],
                                        [(_g(r, "id"), _g(r, "role") or "-", _g(r, "model") or "no AI",
                                          when(_g(r, "since"))) for r in run])) if run else "RUNNING\nnone")
    line = _g(snap, "merge_queue")
    if isinstance(line, list):  # a snapshot of an older koi has no merge queue: no section
        out.append(section("Merge queue", table(["#", "ID", "STAGE", "WAITS FOR"],
                                                [_line_row(e) for e in line], flex=3)) if line else "MERGE QUEUE\nnone")
    nxt = _g(snap, "next", []) or []
    out.append(section("Next", table(["RANK", "ID", "WHY"],
                                     [(_g(e, "rank", "-"), _g(e, "id"),
                                       ", ".join(str(x) for x in _g(e, "tags", []) or [])) for e in nxt], flex=2))
               if nxt else "NEXT\nnone")
    rows = []
    for grp in _g(snap, "waiting", []) or []:
        code = str(_g(grp, "code", ""))
        entries = _g(grp, "entries", []) or []
        first = next((r for e in entries for r in _g(e, "reasons", []) or [] if _g(r, "code") == code), {})
        title = _g(grp, "summary") or (CODES[code].title if code in CODES else _g(first, "text") or code)
        ids = [str(_g(e, "id")) for e in entries]
        clears = _g(first, "clears_when")
        if _g(grp, "summary"):  # one group may hold several roles: say when each starts
            clears = " / ".join(dict.fromkeys(str(_g(r, "clears_when")) for e in entries
                                              for r in _g(e, "reasons", []) or [] if _g(r, "code") == code))
        rows.append((plain(str(title)), len(ids), " ".join(ids), plain(str(clears)) if clears else "-"))
    out.append(section("Waiting", table(["REASON", "COUNT", "TICKETS", "STARTS WHEN"], rows, flex=2))
               if rows else "WAITING\nnone")
    return "\n\n".join(out)
