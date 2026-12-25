"""The texts about tickets: status icons, decisions, conflict resolutions, Telegram's `/status` and `/show`.

Every function returns plain text and never prints. `ops.py` re-exports every name; callers use `ops`."""

from __future__ import annotations

import datetime as dt

from koi import times
from koi.board import Board
from koi.same_files import shares_lines
from koi.store import Store

STATUS_ICON = {
    "backlog": "·", "planned": "○", "in_progress": "▶", "review": "◎", "testing": "⚗",
    "ready_to_merge": "⇡", "split": "⑂", "done": "✔", "needs_human": "!", "paused": "‖", "dropped": "×",
}

CUSTOM_ICON = "◇"  # a workflow stage the default pipeline does not have


def decision_text(d: dict, ticket: bool = True, raw: bool = False) -> str:
    """One decision record as a plain sentence: `12-12 13:51 T-3 model: sonnet - why`. Shared by CLI, web and Telegram."""
    try:
        ts = dt.datetime.fromisoformat(d["ts"]).astimezone().strftime("%m-%d %H:%M")
    except (KeyError, ValueError, TypeError):
        ts = ""
    who = f"{d['ticket_id']} " if ticket and d.get("ticket_id") else ""
    text = f"{ts} {who}{d.get('kind', '')}: {d.get('choice', '')} - {d.get('reason', '')}".strip()
    return text if raw else times.localize(text)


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


def status_text(*args, **kwargs) -> str:
    """Telegram's `/status`: `views.chat.status_text` (imported here: it uses the views, which use ops)."""
    from koi.views import chat

    return chat.status_text(*args, **kwargs)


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


def resolution_text(r: dict) -> str:
    """One line for a ticket's conflict resolution: kind, cost, files."""
    cost = f", ${r['cost']:.2f}" if r["cost"] else ""
    files = f" in {r['files'].replace(',', ', ')}" if r["files"] else ""
    return f"resolved by {r['kind']}{cost}{files}"
