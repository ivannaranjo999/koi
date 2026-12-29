"""The texts about tickets: status icons, decisions, conflict resolutions.

Every function returns plain text and never prints. `ops.py` re-exports every name; callers use `ops`."""

from __future__ import annotations

import datetime as dt

from koi import times
from koi.board import Board
from koi.store import Store
from koi.ticket_times import merge_timings


def decision_text(d: dict, ticket: bool = True, raw: bool = False) -> str:
    """One decision record as a plain sentence: `12-12 13:51 T-3 model: sonnet - why`. Shared by CLI and web."""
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
    parts = [f"{k} {v:.0f}s" if v >= 1 else f"{k} <1s" for k, v in sorted(merge_timings(d).items(), key=lambda kv: _STEP_ORDER.get(kv[0], 9))]
    if not parts:
        return ""
    note = " (verify ran)" if d["data"].get("verify") == "ran" else ""
    return "Merge timing: " + ", ".join(parts) + note


def kind_decisions(store: Store, kind: str, limit: int, tid: str | None = None) -> list[dict]:
    """The newest decisions of one kind: the one selection of `koi get release` and `koi describe release`."""
    return [r for r in store.decisions(tid, 500) if r.get("kind") == kind][:limit]


def decisions_text(store: Store, tid: str | None = None, limit: int = 10, kind: str | None = None,
                   resolver: str | None = None) -> str:
    """`kind="release"`: release decisions only, each followed by its exact input (model prompt, tickets, lines)."""
    rows = kind_decisions(store, kind, limit, tid) if kind else store.decisions(tid, limit)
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


def resolution_text(r: dict) -> str:
    """One line for a ticket's conflict resolution: kind, cost, files."""
    cost = f", ${r['cost']:.2f}" if r["cost"] else ""
    files = f" in {r['files'].replace(',', ', ')}" if r["files"] else ""
    return f"resolved by {r['kind']}{cost}{files}"
