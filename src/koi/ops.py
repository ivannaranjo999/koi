"""Operator commands shared by the CLI and the Telegram bot.

Every function returns plain text and never prints. Unknown ticket ids raise KeyError
(from `Board.get`); callers turn that into a message.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from koi import brain as brain_mod
from koi import gitops, human_actions, mcp_report
from koi import pause as pause_mod
from koi import workflow as workflow_mod
from koi import usage as usage_mod
from koi.board import Board, Ticket
from koi.store import Store

STATUS_ICON = {
    "backlog": "·", "planned": "○", "in_progress": "▶", "review": "◎", "testing": "⚗",
    "ready_to_merge": "⇡", "split": "⑂", "done": "✔", "needs_human": "!", "paused": "‖",
}

CUSTOM_ICON = "◇"  # a workflow stage the default pipeline does not have

PRIORITIES = {1: "urgent", 2: "high", 3: "normal", 4: "low", 5: "someday"}

PERIODS = ("today", "week", "month")


def plan_queue(tickets: list, planning_ids: set[str] | frozenset[str], plan_ahead: int) -> tuple[list, list]:
    """Just-in-time planning: which fresh backlog tickets may go to the planner now, and which must wait.

    Planned-ahead = `planned` tickets without a branch (incl. split children) plus fresh backlog tickets
    being planned right now. Re-plans (`replans` > 0 or a branch) are never limited or counted.
    Fresh priority 1/2 tickets are always allowed, even when the queue is full.
    Returns (allowed, waiting), both ordered by (priority, number)."""
    status = {t.id: t.status for t in tickets}

    def fresh(t) -> bool:
        return (t.status == "backlog" and not t.meta.get("branch") and not (t.meta.get("replans") or 0)
                and all(status.get(d) == "done" for d in t.depends_on))

    ahead = sum(1 for t in tickets if (t.status == "planned" and not t.meta.get("branch"))
                or (fresh(t) and t.id in planning_ids))
    idle = sorted((t for t in tickets if fresh(t) and t.id not in planning_ids), key=lambda t: (t.priority, t.number))
    free = max(0, max(1, int(plan_ahead)) - ahead)
    urgent = [t for t in idle[free:] if t.priority <= 2]  # p1/p2 ideas jump the queue
    return sorted(idle[:free] + urgent, key=lambda t: (t.priority, t.number)), [t for t in idle[free:] if t.priority > 2]


def _is_union(repo, path: str) -> bool:
    """`is_union_file`, but False when the repo cannot be read (the dashboard container mounts only ~/.koi).
    CHANGELOG.md is still recognised without git; other union files are then treated as ordinary files."""
    try:
        return gitops.is_union_file(repo, path)
    except (OSError, gitops.GitError):
        return path == "CHANGELOG.md"


def effective_touches(repo, t) -> list[str]:
    """A ticket's `touches` without literal union-merge files (CHANGELOG.md): those never conflict."""
    out = []
    for p in t.touches:
        if any(c in p for c in "*?[") or not _is_union(repo, p.strip().lstrip("./") or p):
            out.append(p)
    return out


def shares_with(repo, tickets: list, t, workflow=None) -> dict[str, list[str]]:
    """In-flight tickets (branch, in progress/review/testing) whose touches overlap `t`'s: {id: [files]}."""
    from koi.engine import HOLDING_STATUSES, _norm_path, holding_statuses, touches_overlap  # lazy: engine imports ops

    holding = holding_statuses(workflow) if workflow is not None else HOLDING_STATUSES

    mine = effective_touches(repo, t)
    out: dict[str, list[str]] = {}
    for o in tickets:
        if o.id == t.id or o.status not in holding or not o.meta.get("branch"):
            continue
        theirs = effective_touches(repo, o)
        files = [_norm_path(p) for p in mine if touches_overlap([p], theirs)]
        if files:
            out[o.id] = files
    return out


def shares_lines(repo, tickets: list, t, workflow=None) -> list[str]:
    return [f"shares {', '.join(files)} with {oid} (will merge)"
            for oid, files in shares_with(repo, tickets, t, workflow).items()]


def _when(iso) -> str:
    try:
        return dt.datetime.fromisoformat(iso).astimezone().strftime("%a %H:%M")
    except (TypeError, ValueError):
        return ""


def gate_text(gate_info, running: int | None = None, with_resume: bool = True, with_setting: bool = True) -> str:
    """One muted sentence on why koi runs fewer agents than max_parallel; "" at full capacity or without info.

    The gate only limits new starts, so the wording depends on how many agents R run now vs. allowed A (max M):
    R <= A: `Slowed to A of M agents: ...`; R > A >= 1: `Slowing down: ...`; A == 0, R > 0: `Pausing: ...`;
    A == 0, R == 0: `Paused: ...`. Unknown R (old state.json) keeps the old message.
    Shared by `koi status`, the dashboard, Telegram and the pacing decision record.
    """
    if not isinstance(gate_info, dict) or not gate_info.get("message"):
        return ""
    allowed, mx = gate_info.get("allowed"), gate_info.get("max")
    if gate_info.get("kind") in ("", "full", None) or (isinstance(allowed, int) and isinstance(mx, int) and allowed >= mx):
        return ""
    if running is None:
        running = gate_info.get("running")
    if not isinstance(running, int) or isinstance(running, bool):
        running = None
    numbers = str(gate_info.get("numbers") or "")
    when = _when(gate_info.get("resume_at")) if gate_info.get("resume_at") else ""
    text = str(gate_info["message"]).rstrip(".")
    resume_added = False
    if isinstance(allowed, int) and isinstance(mx, int) and running is not None:
        if allowed == 0 and running > 0:
            # "until <time>" is part of the Pausing sentence, so it stays even with with_resume=False
            text = (f"Pausing: the {running} running agent{'s' if running != 1 else ''} "
                    f"{'finishes' if running == 1 else 'finish'}, then koi waits" + (f" until {when}" if when else ""))
            resume_added = True
        elif allowed >= 1 and running > allowed and numbers:
            n = running - allowed
            text = (f"Slowing down: {running} agent{'s' if running != 1 else ''} running, no new agent starts until "
                    f"{n} finish{'es' if n == 1 else ''} (limit now {allowed} of {mx}: {numbers})")
        elif allowed >= 1 and numbers:
            text = f"Slowed to {allowed} of {mx} agents: {numbers}"
    if with_resume and when and not resume_added:
        text += f"; back to full about {when}"
    if with_setting and gate_info.get("setting"):
        text += f" (your setting: {gate_info['setting']})"
    return text


def gate_line(gate_info, running: int | None = None, with_resume: bool = True, with_setting: bool = True) -> str:
    """Alias of `gate_text` kept for the dashboard and `koi status` callers."""
    return gate_text(gate_info, running, with_resume, with_setting)


def gate_info_of(gate, max_parallel: int, running: int) -> dict:
    """Structured gate (same keys as the supervisor's `gate_info`) for callers without a supervisor (Telegram, engine).

    `max` is this project's `max_parallel`; the supervisor's own `_gate_info` uses the global cap instead.
    `running` should be `Engine.running_for_gate()` (all projects when the subscription budget is shared).
    """
    return {"kind": gate.kind or ("full" if gate.allowed >= max_parallel else ""), "allowed": min(gate.allowed, max_parallel),
            "max": max_parallel, "message": gate.message or gate.reason, "reason": gate.reason, "numbers": gate.numbers,
            "resume_at": gate.resume_at.isoformat() if gate.resume_at else None,
            "setting": getattr(gate, "setting", None), "running": running,
            "cause": getattr(gate, "cause", "") or _cause_of_kind(gate.kind),
            "windows": list(getattr(gate, "windows", []) or []), "also": getattr(gate, "also", "")}


def _cause_of_kind(kind) -> str:
    from koi.budget import CAUSE_OF_KIND  # lazy: budget imports config only, keep ops light
    return CAUSE_OF_KIND.get(kind or "", "")


CAUSE_LABEL = {"week_pace": "Week pacing", "session_pace": "Session pacing", "usage_line": "Usage line",
               "unknown_usage": "Usage unknown", "api_cap": "API budget", "paused": "Paused by you",
               "same_file_cap": "Same-file cap", "no_work": "No ready work", "full": "Full speed",
               "held": "Held back", "usage_pause": pause_mod.LABEL["usage_pause"]}
_WAY_BACK = {"week_pace": "full speed again when the week catches up",
             "session_pace": "full speed again when the session catches up",
             "usage_line": "full speed again after the usage reset",
             "unknown_usage": "full speed again once koi can read your Claude usage",
             "api_cap": "full speed again when the spending cap resets"}


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def speed_info(gate_info, running: int | None = None, mx: int | None = None, paused: bool = False,
               same_file: int = 0, uncapped: int | None = None, *, pause: dict | None = None,
               ready: int | None = None) -> dict:
    """Why koi runs fewer agents than it may, as data (T-299): `cause`, `label`, `text` (one sentence, never empty),
    `short` (top-bar pill), the agent numbers, the windows and the settings that change it.

    T-365: `pause` (`pause.pause_state`) names a pause (by you, week/session pacing, usage limit...) and wins over
    the gate; `ready` > 0 never ends as "No ready work" (that is `held`: ready tickets wait for something else).
    Causes: paused (by you) > a usage pause > the gate's (week_pace | session_pace | usage_line | unknown_usage | api_cap) >
    same_file_cap > no_work > full. Old state.json without `cause`/`windows` falls back to the gate's kind.
    """
    gi = gate_info if isinstance(gate_info, dict) else {}
    running = _int(running) if running is not None else _int(gi.get("running"))
    mx = _int(mx) or _int(gi.get("max"))
    allowed = _int(gi.get("allowed"))
    gmax = _int(gi.get("max"))
    smax, sallowed, uncapped = _int(gi.get("scope_max")), _int(gi.get("scope_allowed")), _int(uncapped)
    # the gate limits only its own scope (one project or one shared budget); the rest of koi keeps its slots
    if smax is not None and sallowed is not None and uncapped is not None and mx is not None:
        if uncapped > smax:  # unclamped sizes: max_agents_total caps the sum, not the scope's share
            allowed = min(mx, sallowed + (uncapped - smax))
    elif allowed is not None and gmax is not None and mx is not None and mx > gmax:  # old state.json / callers
        allowed = max(0, mx - (gmax - allowed))
    limited = bool(gi.get("message")) and gi.get("kind") not in ("", "full", None) and allowed is not None \
        and mx is not None and allowed < mx
    cause = "full"
    if pause is None and paused:
        pause = {"by": "you", "cause": "paused", "until": None, "numbers": ""}
    if pause:
        cause = "paused" if pause.get("by") == "you" else pause.get("by") or "usage_pause"
    elif limited:
        cause = gi.get("cause") or _cause_of_kind(gi.get("kind")) or "usage_line"
    elif running is not None and mx is not None and running < mx:
        cause = "same_file_cap" if same_file else "held" if _int(ready) else "no_work"
    agents = (f"{running} of {mx} agents" if running is not None and mx is not None
              else f"up to {mx} agents" if mx is not None else "")
    label = CAUSE_LABEL.get(cause, cause.replace("_", " ").capitalize())
    when = _when(gi.get("resume_at")) if limited and gi.get("resume_at") else ""
    if pause:
        text = f"{pause_mod.pause_text(pause)}. {agents or 'no new agents'}"
        when, limited = "", False
    elif cause == "full":
        text = f"Full speed: {agents}" if agents else "Full speed"
    elif cause == "same_file_cap":
        n = int(same_file)
        text = (f"Same-file cap: {n} ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''} because in-flight "
                f"tickets touch the same files (limits.max_same_file). {agents}; full speed again when those merge")
    elif cause == "held":
        n = int(ready)
        text = f"Held back: {n} ready ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''}; see koi ls for why. {agents}"
    elif cause == "no_work":
        text = f"No ready work: {agents}; the rest waits for dependencies, reviews or you"
    else:
        detail = str(gi.get("numbers") or gi.get("message") or "").rstrip(".")
        if gi.get("also"):
            detail += f"; also {gi['also']}"
        eff = agents
        if allowed is not None and running is not None and mx is not None:  # the effect, worded as in T-298
            if allowed == 0 and running > 0:
                eff = (f"Pausing: the {running} running agent{'s' if running != 1 else ''} "
                       f"{'finishes' if running == 1 else 'finish'}, then koi waits")
            elif allowed == 0:
                eff = f"Paused: 0 of {mx} agents"
            elif running > allowed:
                n = running - allowed
                eff = (f"Slowing down: {running} of {mx} agents running, no new agent starts until "
                       f"{n} finish{'es' if n == 1 else ''} (limit {allowed})")
            else:
                eff = f"{agents} (limit {allowed})"
        way = f"full speed again around {when}" if when else _WAY_BACK.get(cause, "full speed again later")
        text = f"{label}: {detail}. {eff}; {way}" if detail else f"{label}. {eff}; {way}"
        if gi.get("setting"):
            text += f" (setting: {gi['setting']})"
    short = label + (f" · {running}/{mx}" if running is not None and mx is not None else "")
    settings = []
    if cause in ("week_pace", "session_pace", "usage_line", "unknown_usage", "api_cap", "full", "no_work", "usage_pause", "held"):
        for k in ([gi.get("setting")] if gi.get("setting") else []) + (
                ["billing.pace", "billing.pace_week_slow", "billing.reserve_for_me"] if cause != "api_cap" else []) \
                + ["billing.max_parallel"]:
            if k and k not in settings:
                settings.append(k)
    elif cause == "same_file_cap":
        settings = ["limits.max_same_file", "billing.max_parallel"]
    return {"cause": cause, "label": label, "text": text, "short": short, "running": running, "max": mx,
            "allowed": 0 if pause else allowed if limited else mx, "paused": bool(pause), "windows": list(gi.get("windows") or []),
            "also": gi.get("also") or "", "resume_at": (pause.get("until") if pause else gi.get("resume_at") if limited else None), "settings": settings}


def speed_sentence(gate_info, running: int | None = None, mx: int | None = None, paused: bool = False,
                   same_file: int = 0, uncapped: int | None = None, *, pause: dict | None = None,
                   ready: int | None = None) -> str:
    """One plain sentence: root cause, numbers, effect, way back; `Full speed: 2 of 2 agents` when unrestricted."""
    return speed_info(gate_info, running, mx, paused, same_file, uncapped, pause=pause, ready=ready)["text"]


def all_projects_speed(gate_info, speed) -> str:
    """The whole-koi speed sentence for `koi status` with several projects (T-299), from the supervisor's facts."""
    sp = speed if isinstance(speed, dict) else {}
    gi = gate_info if isinstance(gate_info, dict) else {}
    running = _int(sp.get("running"))
    return speed_sentence(gate_info, running=running if running is not None else _int(gi.get("running")),
                          mx=_int(sp.get("max")) or _int(gi.get("max")), paused=bool(sp.get("paused")),
                          same_file=_int(sp.get("same_file")) or 0, uncapped=sp.get("uncapped"),
                          pause=sp.get("pause") if isinstance(sp.get("pause"), dict) else None, ready=_int(sp.get("ready")))


def decision_text(d: dict, ticket: bool = True) -> str:
    """One decision record as a plain sentence: `12-12 13:51 T-3 model: sonnet - why`. Shared by CLI, web and Telegram."""
    try:
        ts = dt.datetime.fromisoformat(d["ts"]).astimezone().strftime("%m-%d %H:%M")
    except (KeyError, ValueError, TypeError):
        ts = ""
    who = f"{d['ticket_id']} " if ticket and d.get("ticket_id") else ""
    return f"{ts} {who}{d.get('kind', '')}: {d.get('choice', '')} - {d.get('reason', '')}".strip()


_STEP_ORDER = {"fetch_merge": 0, "verify": 1, "push": 2, "release": 3}  # stored JSON may sort keys


def merge_timing_text(d: dict) -> str:
    """`Merge timing: fetch_merge 3s, verify 41s, push 2s (verify ran)` from a merge decision; "" for old
    decisions without `timings` (or any malformed data)."""
    if not isinstance(d, dict) or d.get("kind") != "merge":
        return ""
    data = d.get("data")
    tm = data.get("timings") if isinstance(data, dict) else None
    if not isinstance(tm, dict):
        return ""
    parts = [f"{k} {v:.0f}s" if v >= 1 else f"{k} <1s" for k, v in sorted(tm.items(), key=lambda kv: _STEP_ORDER.get(kv[0], 9)) if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not parts:
        return ""
    note = ""
    if data.get("verify") == "reused":
        saved = data.get("saved_s")
        note = " (verify reused" + (f", saved ~{saved / 60:.1f} min" if isinstance(saved, (int, float)) and saved else "") + ")"
    elif data.get("verify") == "ran":
        note = " (verify ran)"
    return "Merge timing: " + ", ".join(parts) + note


def decisions_text(store: Store, tid: str | None = None, limit: int = 10, kind: str | None = None,
                   resolver: str | None = None) -> str:
    """`kind="release"`: release decisions only, each followed by its exact input (model prompt, tickets, lines)."""
    rows = store.decisions(tid, limit if not kind else 500)
    if kind:
        rows = [r for r in rows if r.get("kind") == kind][:limit]
    if not rows:
        return f"no decisions recorded for {tid} yet" if tid else "no decisions recorded yet"
    if not kind:
        lines = []
        for d in rows:
            lines.append(decision_text(d, ticket=tid is None))
            if tid and (mt := merge_timing_text(d)):
                lines.append("    " + mt)
        if tid and resolver:
            lines.append(resolver)
        return "\n".join(lines)
    out = []
    for d in rows:
        out.append(decision_text(d, ticket=False))
        data = d.get("data") or {}
        if data.get("prompt"):
            out.append("  input sent to the model:\n" + "\n".join("    " + ln for ln in str(data["prompt"]).splitlines()))
        elif data:
            out.append(f"  tickets: {', '.join(data.get('tickets') or []) or '-'}")
            out.append(f"  unreleased lines: {len(data.get('lines') or [])}; open children: {data.get('open_children') or {}}")
            out.append("  (the model was not asked)")
    return "\n".join(out)


def status_text(cfg, store: Store, board: Board, running: bool, all_tickets: bool = False, usage=None,
                gate_info=None, speed=None, show_speed: bool = True) -> str:
    state = "running" if running else "stopped"
    own_pause = pause_mod.pause_state(store)
    if own_pause:
        state += ", " + pause_mod.pause_text(own_pause)
    lines = [f"koi · {cfg.name} · {state} · {cfg.billing.mode} · {cfg.runner.kind} runner"]
    sp = speed if isinstance(speed, dict) else {}
    gi_ = gate_info if isinstance(gate_info, dict) else {}
    # the supervisor's whole-koi facts first (every project, max_agents_total), then the gate, then this project
    gr = _int(sp.get("running"))
    if gr is None:
        gr = _int(gi_.get("running"))
    if gr is None:  # old state.json or no supervisor: this project's runs
        gr = len(store.active_runs())
    mx = _int(sp.get("max")) or _int(gi_.get("max")) or cfg.billing.max_parallel
    # T-299: always one sentence on speed (cause, numbers, effect, way back), "Full speed: 2 of 2 agents" too
    if running and show_speed:  # a stopped koi runs nothing; the header already says so
        lines.append("  " + speed_sentence(gate_info, running=gr, mx=mx, paused=store.get("paused") == "1",
                                           same_file=_int(sp.get("same_file")) or 0, uncapped=sp.get("uncapped"),
                                           pause=own_pause, ready=_int(sp.get("ready"))))
    if cfg.runner.kind == "docker":
        from koi import lifecycle
        st = lifecycle.image_state(cfg.runner.image)
        if st["exists"] and (st["stale"] or st.get("label_missing")):
            lines.append(f"  ⚠ {lifecycle.STALE_IMAGE_TEXT if st['stale'] else lifecycle.STALE_LABEL_TEXT}")
    from koi import autoideas
    for a in autoideas.cached_alerts(store)[:5]:  # koi's own problems: alerts, never tickets (T-267)
        lines.append(f"  ⚠ koi health: {a['text']}")
    if usage and usage_mod.any_reset_unknown(usage):  # the supervisor's last reading; only when a reset is missing
        lines.append(f"  usage: {usage.summary()}")
    if usage:
        from koi import budget as budget_mod
        for pl in budget_mod.pace_lines(usage, cfg):
            lines.append(f"  {pl}")
    active = {r["ticket_id"]: r for r in store.active_runs()}
    tickets = board.tickets()
    _, waiting = plan_queue(tickets, set(active), cfg.limits.plan_ahead)
    waiting_ids = {t.id for t in waiting}
    all_t = tickets
    if not all_tickets:
        tickets = [t for t in tickets if t.status != "done"]
    if not tickets:
        lines.append("  (no open tickets — add one with `koi idea \"...\"`)")
    for t in tickets:
        run = active.get(t.id)
        extra = f"  ← {run['role']} working (run {run['id']})" if run else ""
        cost = store.cost_for_ticket(t.id)
        cost_s = f" ${cost:.2f}" if cost else ""
        if t.id in waiting_ids:
            extra += "  ⏳ waiting to be planned"
        rating = t.meta.get("complexity") or "?"
        if t.meta.get("risk") == "sensitive":
            rating += ", sensitive"
        summary = board.split_summary(t, all_t)
        if summary:
            extra += f"  {summary}"
        lines.append(f"  {STATUS_ICON.get(t.status, CUSTOM_ICON)} {t.id} [{workflow_mod.lane_label(t.status, cfg.workflow)}] {t.title} ({rating}){cost_s}{extra}")
        if t.status == "ready_to_merge" and (parked := store.get(f"merge_parked:{t.id}")):
            reserved = t.id in (store.get("resolver_reserved") or "").split(",")
            lines.append(f"      waiting for the conflict resolver ({json.loads(parked).get('why', '')}); "
                         "other ready tickets merge first" + ("; slot reserved for the resolver" if reserved else ""))
        for r in store.resolutions(ticket_id=t.id):
            if r["kind"] != "none":
                lines.append(f"      conflict: {resolution_text(r)}")
    tot = conflict_totals(store)
    if any(tot[k]["count"] for k in CONFLICT_KINDS[1:]):
        lines.append("merges: " + ", ".join(f"{k} {v['count']}" + (f" (${v['cost']:.2f})" if v["cost"] else "")
                                            for k, v in tot.items()))
    mine = open_human_actions(board)
    if mine:
        lines.append("Needs you:")
        for t, a in mine:
            lines.append(f"  {t.id} {a['id']}{' [blocking]' if a.get('blocking') else ''} {a.get('what', '')}"
                         f"  (koi todo done {t.id} {a['id']})")
    broken = board.broken()
    if broken:
        lines.append("broken tickets (koi skips them; " + broken[0].HINT + "):")
        lines += [f"  ✗ {b.describe()}" for b in broken]
    decs = store.decisions(None, 3)
    if decs:
        lines.append("last decisions (koi show <ticket> for more):")
        lines += [f"  {decision_text(d)}"[:160] for d in decs]
    events = store.events(5)
    if events:
        lines.append("recent:")
        for e in reversed(events):
            ts = dt.datetime.fromisoformat(e["ts"]).astimezone().strftime("%H:%M")
            lines.append(f"  {ts} {e['ticket_id'] or '':6} {e['message'].splitlines()[0][:110]}")
    return "\n".join(lines)


def create_goal(board: Board, text: str, details: str | None = None, priority: int = 3, kind: str = "feature",
                requested_by: str | None = None) -> str:
    title = text.strip()
    body = f"## Goal\n{title}\n"
    if details:
        body += f"\n## Details\n{details}\n"
    t = board.create(title, body, status="backlog", priority=priority, kind=kind,
                     **({"requested_by": requested_by} if requested_by else {}))
    if t.kind == "bug":
        return f"{t.id} created as a bug; the planner picks it up next"
    return f"{t.id} created; the planner picks it up next"


def show_text(cfg, board: Board, store: Store, tid: str, decisions: int = 5, resolver: str | None = None) -> str:
    t = board.get(tid)
    lines = [f"requested by: {t.requested_by}"] if t.requested_by else []  # absent on old tickets: no line
    lines.append(t.text())
    lines += shares_lines(cfg.repo, board.tickets(), t, cfg.workflow)
    hs = board.handoffs(t.id)
    if hs:
        lines += [f"--- latest handoff: {hs[-1].name} ---", hs[-1].read_text()]
    decs = store.decisions(t.id, decisions)
    if decs:
        lines.append(f"--- decisions, newest first (more: koi show {t.id} -n 20) ---")
        for d in decs:
            lines.append(f"  {decision_text(d, ticket=False)}")
            if mt := merge_timing_text(d):
                lines.append("      " + mt)
        if resolver:
            lines.append(f"  {resolver}")
    runs = store.runs(t.id, 10)
    if runs:
        lines.append("--- runs ---")
        for r in runs:
            lines.append(f"  run {r['id']} {r['role']:<10} {r['status']:<11} {r['outcome'] or '':<14} "
                         f"${r['cost_usd'] or 0:.2f} turns={r['num_turns']} {r['workdir']}")
            if r["model_reason"]:
                lines.append(f"      model {r['model']}: {r['model_reason']}")
    return "\n".join(lines)


def retry(board: Board, tid: str, note: str | None = None, to: str | None = None, workflow=None) -> str:
    from koi.engine import ACTIVE_STATUSES, active_statuses  # lazy: engine imports ops

    active = active_statuses(workflow) if workflow is not None else ACTIVE_STATUSES

    t = board.get(tid)
    target = to or t.meta.get("return_to") or "planned"
    if target not in active:
        target = "in_progress" if t.meta.get("branch") else "planned"
    if note:
        board.update(t.id, log=f"human note: {note}")
    board.update(t.id, status=target, attempts=0, bounces=0, docs_bounces=0, conflicts=0, infra_failures=0, return_to=None,
                 log=f"human: retry from {target}")
    return f"{t.id} moved to {target}"


def set_status(board: Board, tid: str, status: str, note: str) -> str:
    t = board.get(tid)
    extra = {"return_to": t.status} if status == "paused" else {}
    board.update(t.id, status=status, log=f"human: {note}", **extra)
    return f"{t.id} moved to {status}"


def set_priority(board: Board, tid: str, priority: int) -> str:
    t = board.get(tid)
    board.update(t.id, priority=priority, log=f"human: priority -> {priority}")
    return f"{t.id} priority {priority} ({PRIORITIES.get(priority, '')})"


def set_kind(board: Board, tid: str, kind: str) -> str:
    t = board.get(tid)
    board.update(t.id, kind=kind, log=f"human: kind -> {kind}")
    return f"{t.id} marked as {kind}"


def _brain_warnings(cfg, store: Store, tid: str) -> None:
    """Warn (event only) about broken wikilinks and notes near the line limit. Never raises."""
    try:
        parts = [f"broken link {b}" for b in brain_mod.broken_links(cfg.brain_dir)]
        for f in sorted(cfg.brain_dir.glob("*.md")):
            if brain_mod.size_warning(f.read_text(), cfg.brain.max_note_lines):
                parts.append(f"{f.stem} is near the {cfg.brain.max_note_lines}-line limit; koi splits it when it goes over")
        if parts:
            store.event("brain_warning", "; ".join(parts)[:1000], tid)
    except Exception as e:
        store.event("brain_error", f"brain check failed: {e}", tid)


def apply_brain(cfg, store: Store, t) -> None:
    """A ticket merged (or was marked done): apply its staged brain notes and log it. Never raises."""
    if not cfg.brain.enabled:
        return
    try:
        archived: list[str] = []
        applied = brain_mod.after_merge(cfg.brain_dir, cfg.brain_pending_dir, t.id, t.title,
                                       append_only=cfg.brain.append_only,
                                       max_lines=cfg.brain.max_note_lines, archived=archived)
        if archived:
            store.event("brain_archived", "; ".join(archived)[:1000], t.id)
        store.event("brain_applied", "brain updated" + (": " + ", ".join(applied) if applied else ""), t.id)
        _brain_warnings(cfg, store, t.id)
    except Exception as e:  # a brain problem must never block a merge
        store.event("brain_error", f"could not update brain: {e}", t.id)


def settle_brain(cfg, store: Store, t) -> None:
    """A ticket finished without its own merge (done split parent, dropped): settle its pending notes.
    Stale whole-file notes never overwrite live ones. Never raises."""
    if not cfg.brain.enabled:
        return
    try:
        archived: list[str] = []
        applied, skipped = brain_mod.settle(cfg.brain_dir, cfg.brain_pending_dir, t.id, t.title, t.status,
                                            append_only=cfg.brain.append_only,
                                            max_lines=cfg.brain.max_note_lines, archived=archived)
        if archived:
            store.event("brain_archived", "; ".join(archived)[:1000], t.id)
        store.event("brain_applied", "brain updated" + (": " + ", ".join(applied) if applied else ""), t.id)
        if skipped:
            store.event("brain_skipped", "kept newer live note: " + ", ".join(skipped), t.id)
        _brain_warnings(cfg, store, t.id)
    except Exception as e:
        store.event("brain_error", f"could not settle brain: {e}", t.id)


def settled_pending(cfg, board: Board) -> list:
    """Tickets that are done or dropped but still have a pending brain folder (never raises)."""
    root = cfg.brain_pending_dir
    try:
        names = sorted(d.name for d in root.iterdir() if d.is_dir() and not d.is_symlink())
    except OSError:
        return []
    out = []
    for name in names:
        try:
            t = board.get(name)
        except Exception:
            continue  # unknown or broken ticket: leave the folder alone
        if t.status in ("done", "dropped"):
            out.append(t)
    return out


def mark_done(cfg, store: Store, board: Board, tid: str, note: str) -> str:
    """A human says the ticket is done (merged by hand): set the status and update the brain."""
    t = board.get(tid)
    if t.status != "done":
        # Brain first: the coordinator's settle only looks at done/dropped tickets, so it cannot
        # reach this folder (and apply it stale-safe) between the two steps.
        apply_brain(cfg, store, t)
    return set_status(board, t.id, "done", note)


def open_human_actions(board: Board) -> list[tuple[Any, dict]]:
    """(ticket, action) for every open human action of every ticket that is not done-and-clean."""
    return [(t, a) for t in board.tickets() for a in human_actions.open_actions(t)]


def resolve_human_action(board: Board, tid: str, action_id: str, apply: bool = False) -> str:
    """Mark an action done. Resolving the last blocking one lets a ticket held back from `done` finish.
    `apply=True` (explicit human calls only) first writes the action's `setting`; ValueError leaves it open."""
    t = board.get(tid)
    acts = human_actions.apply(t, action_id) if apply else human_actions.resolve(t, action_id)
    changes: dict = {"human_actions": acts}
    msg = f"{t.id}: action {action_id.upper()} " + ("applied and resolved" if apply else "resolved")
    t2 = Ticket(t.path, {**t.meta, "human_actions": acts}, t.body)
    if t.status == "needs_human" and t.meta.get("return_to") == "done" and not human_actions.blocking_open(t2):
        changes.update(status="done", return_to=None)
        msg += "; no blocking actions left, the ticket is done"
    board.update(t.id, log=f"human action {action_id.upper()} resolved", **changes)
    return msg


def pause(store: Store, board: Board, tid: str | None = None) -> str:
    if tid:
        return set_status(board, tid, "paused", "paused")
    store.set("paused", "1")
    return "koi paused: no new runs start (running ones finish). `koi resume` to continue."


def resume(store: Store, board: Board, tid: str | None = None, force: bool = False) -> str:
    if tid:
        t = board.get(tid)
        board.update(t.id, status=t.meta.get("return_to") or "planned", return_to=None, log="human: resumed")
        return f"{t.id} resumed"
    store.set("paused", None)
    if force:
        store.set("paused_until", None)
        store.set("pause_info", None)
    return "koi resumed"


def brain_token_lines(store: Store, since_iso: str) -> list[str]:
    """Average tokens per run with and without the brain, per role. Roles missing either side are left out."""
    by_role: dict[str, dict[int, tuple[int, float]]] = {}
    for r in store.tokens_by_brain(since_iso):
        by_role.setdefault(r["role"], {})[int(r["brain"])] = (int(r["runs"]), float(r["avg_tokens"] or 0))
    rows = []
    for role, sides in by_role.items():
        if 0 not in sides or 1 not in sides:
            continue
        (n_no, avg_no), (n_yes, avg_yes) = sides[0], sides[1]
        diff = f"{(avg_yes - avg_no) / avg_no * 100:+.0f}%" if avg_no else "n/a"
        rows.append(f"  {role:<10} with brain {avg_yes:>10,.0f} (runs={n_yes})  "
                    f"without {avg_no:>10,.0f} (runs={n_no})  {diff}")
    if not rows:
        return []
    return ["Tokens per run (avg, input + cache read + output), with brain / without brain:"] + rows


def _usd(v: float) -> str:
    return f"${v:.2f}"


def ticket_cost_lines(store: Store, since_iso: str) -> list[str]:
    """`koi cost` tables: cost per ticket (highest first) and the 5 most expensive runs.
    Turns and cached tokens are `-` when not recorded (runs from before they were stored, or zero)."""
    tickets = store.cost_by_ticket(since_iso)
    if not tickets:
        return []
    lines = [f"Cost per ticket ({len(tickets)} ticket(s), highest first):",
             f"  {'ticket':<10} {'runs':>5} {'cost':>9}"]
    lines += [f"  {r['ticket_id']:<10} {r['runs']:>5} {_usd(r['cost']):>9}" for r in tickets]
    runs = store.top_runs(since_iso, 5)
    if runs:
        lines += ["", f"Most expensive runs (top {len(runs)}):",
                  f"  {'run':>5} {'ticket':<10} {'role':<10} {'model':<8} {'turns':>6} {'cached tokens':>14} {'cost':>9}"]
        for r in runs:
            turns = str(r["turns"]) if r["turns"] else "-"
            cached = f"{r['cache_read']:,}" if r["cache_read"] else "-"
            lines.append(f"  {r['id']:>5} {r['ticket_id']:<10} {r['role']:<10} {r['model'] or '-':<8} "
                         f"{turns:>6} {cached:>14} {_usd(r['cost']):>9}")
    return [""] + lines


def period_start(period: str) -> dt.datetime:
    now = dt.datetime.now(dt.timezone.utc)
    starts = {"today": now.replace(hour=0, minute=0, second=0, microsecond=0),
              "week": now - dt.timedelta(days=7),
              "month": now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)}
    if period not in starts:
        raise ValueError(f"unknown period {period!r}; use one of {', '.join(PERIODS)}")
    return starts[period]


def cost_text(cfg, store: Store, board: Board, period: str = "month") -> str:
    since = period_start(period)
    rows = store.cost_by_role(since.isoformat())
    total = sum(r["cost"] or 0 for r in rows)
    lines = [f"Cost since {since.astimezone():%Y-%m-%d %H:%M} (API-equivalent on subscriptions): ${total:.2f}"]
    for r in rows:
        lines.append(f"  {r['role']:<10} runs={r['runs']:<4} ${r['cost'] or 0:7.2f}  "
                     f"in={r['input'] or 0:>9} out={r['output'] or 0:>8}")
    lines += brain_token_lines(store, since.isoformat())
    lines += ticket_cost_lines(store, since.isoformat())
    lines += mcp_report.cost_lines(store, since.isoformat())
    done = [t for t in board.tickets() if t.status == "done"]
    if done:
        per = [store.cost_for_ticket(t.id) for t in done]
        lines.append(f"Average per finished ticket: ${sum(per) / len(per):.2f} over {len(done)} ticket(s)")
    lines += conflict_lines(store, since.isoformat())
    return "\n".join(lines)


def resolution_text(r: dict) -> str:
    """One line for a ticket's conflict resolution: kind, cost, files."""
    cost = f", ${r['cost']:.2f}" if r["cost"] else ""
    files = f" in {r['files'].replace(',', ', ')}" if r["files"] else ""
    return f"resolved by {r['kind']}{cost}{files}"


CONFLICT_KINDS = ("none", "auto", "resolver", "programmer")


def conflict_totals(store: Store, since_iso: str | None = None) -> dict[str, dict]:
    """{kind: {"count": n, "cost": usd}} for every conflict kind (zeros included)."""
    tot = {k: {"count": 0, "cost": 0.0} for k in CONFLICT_KINDS}
    for r in store.resolutions(since_iso):
        tot[r["kind"]]["count"] += 1
        tot[r["kind"]]["cost"] += r["cost"]
    return tot


def conflict_lines(store: Store, since_iso: str) -> list[str]:
    """The "Merge conflicts" section of `koi cost`; empty when there was no merge in the period."""
    tot = conflict_totals(store, since_iso)
    if not any(v["count"] for v in tot.values()):
        return []
    return ["Merge conflicts (by how the merge was resolved):"] + [
        f"  {k:<10} merges={v['count']:<4} ${v['cost']:7.2f}" for k, v in tot.items()]


def usage_text(u: usage_mod.Usage | None, full: bool = False, cfg=None) -> str:
    if not u:
        return "Could not read subscription usage (API key login, or the /usage format changed)."
    text = u.raw if full else u.raw.split("\n\nWhat's contributing")[0].strip()
    if usage_mod.any_reset_unknown(u):  # the raw /usage text has no reset time for that window: say so
        text += f"\n{u.summary()}"
    if cfg is not None:
        from koi import budget as budget_mod

        lines = budget_mod.pace_lines(u, cfg)
        if lines:
            text += "\n" + "\n".join(lines)
    return text


def smoke_probe() -> dict[str, str]:
    """Read-only check that this code can load every project on this machine: name -> "ok" or the error.

    Used by the supervisor before it restarts on new code (`koi smoke`). Loads each project's config and
    reads its board; never opens the database, migrates or creates a file or folder."""
    from koi import config as config_mod

    out: dict[str, str] = {}
    for name in config_mod.projects():
        try:
            cfg = config_mod.load(name)
            if not cfg.board_dir.is_dir():
                raise FileNotFoundError(f"board folder missing: {cfg.board_dir}")
            Board.for_config(cfg).tickets()
            out[name] = "ok"
        except Exception as e:  # report every project, not only the first broken one
            out[name] = f"{type(e).__name__}: {e}"[:300]
    return out


def workflow_removal(name: str, old_wf, wf_new, move_to: str | None, flag: str = "move_to") -> tuple[list[str], list]:
    """(removed stage ids, tickets to move) when a project's workflow changes from old_wf to wf_new.

    Raises ValueError (nothing changed) when tickets sit in a removed stage and `move_to` is not a surviving
    stage, or when the engine is running one of them. `flag` only names the option in the messages.
    """
    from koi import paths, workflow as w

    removed = w.removed_stages(old_wf, wf_new)
    if not removed:
        return [], []
    board = Board(paths.board_dir(name), stages=wf_new.ids)
    occupied = [t for t in board.tickets() if t.status in removed or t.meta.get("return_to") in removed]
    if not occupied:
        return removed, []
    where = ", ".join(f"{t.id} ({t.status})" if t.status in removed else f"{t.id} (paused, back to {t.meta.get('return_to')})"
                      for t in occupied)
    if not move_to:
        raise ValueError(f"stage(s) {', '.join(removed)} would be removed while tickets are in them: {where}\n"
                         f"nothing was changed. Name a stage that stays with {flag} to move them.")
    if move_to not in wf_new.ids:
        raise ValueError(f"{move_to!r} is not a stage of the new workflow ({', '.join(wf_new.ids)}); nothing was changed")
    busy = {r["ticket_id"] for r in Store(paths.project_db(name)).active_runs()}
    running = [t.id for t in occupied if t.id in busy]
    if running:
        raise ValueError(f"the engine is running {', '.join(running)} in a stage that would be removed; "
                         "wait for the run to end, then try again. Nothing was changed.")
    return removed, occupied


def workflow_move(name: str, wf_new, removed: list[str], moving: list, move_to: str) -> list[str]:
    """Move the tickets found by workflow_removal to `move_to` (one log line each); returns their ids."""
    from koi import paths

    board = Board(paths.board_dir(name), stages=wf_new.ids)
    for t in moving:
        changes = {}
        gone = t.status if t.status in removed else t.meta.get("return_to")
        if t.status in removed:
            changes["status"] = move_to
        if t.meta.get("return_to") in removed:
            changes["return_to"] = move_to
        board.update(t.id, log=f"workflow change: {gone} removed, moved to {move_to}", **changes)
    return [t.id for t in moving]
