"""Why koi is paused, as one sentence (T-365). Pure helpers, no engine imports.

A pause is either manual (`store["paused"] == "1"`) or a usage pause (`store["paused_until"]` in the future, with its
cause kept in `store["pause_info"]` as JSON). `pause_state` reads both from a store; `pause_text` is the one sentence
that `koi status`, `koi ls`, `/api/queue`, `/api/overview` and the dashboard show.
"""
from __future__ import annotations

import datetime as dt
import json

from koi import reason, times

LABEL = {"you": "Paused by you", "week_pace": "Paused by week pacing", "session_pace": "Paused by session pacing",
         "usage_line": "Paused by the usage limit", "unknown_usage": "Paused: koi cannot read your usage",
         "api_cap": "Paused by the API budget", "usage_pause": "Paused for usage"}
YOU_HINT = "resume with koi resume or Resume on the board"
USAGE_CAUSES = tuple(k for k in LABEL if k != "you")


def info_of_gate(gate, until: dt.datetime) -> dict:
    """The record stored with `paused_until` from the budget gate that caused the pause (None gate: unknown cause)."""
    from koi.budget import CAUSE_OF_KIND  # lazy: keeps this module light
    cause = getattr(gate, "cause", "") or CAUSE_OF_KIND.get(getattr(gate, "kind", "") or "", "") or "usage_pause"
    return {"cause": cause, "numbers": str(getattr(gate, "numbers", "") or ""),
            "reason": str(getattr(gate, "reason", "") or ""), "window": str(getattr(gate, "window", "") or ""),
            "line": getattr(gate, "line", None),
            "until": until.astimezone(dt.timezone.utc).isoformat()}


def pause_state(store, now: dt.datetime | None = None) -> dict | None:
    """`{"by", "cause", "until", "numbers", "window", "line"}` while koi is paused (manual first, then a usage pause), else None.
    A pause without `pause_info` (made before T-365) is cause `usage_pause`."""
    if store.get("paused") == "1":
        return {"by": "you", "cause": "paused", "until": None, "numbers": "", "window": "", "line": None}
    raw = store.get("paused_until")
    if not raw:
        return None
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        until = dt.datetime.fromisoformat(raw)
        if until.tzinfo is None:
            until = until.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    if until <= now:
        return None
    try:
        info = json.loads(store.get("pause_info") or "{}")
    except ValueError:
        info = {}
    info = info if isinstance(info, dict) else {}
    cause = info.get("cause") if info.get("cause") in USAGE_CAUSES else "usage_pause"
    line = info.get("line") if isinstance(info.get("line"), int) else None
    return {"by": cause, "cause": cause, "until": until.isoformat(), "numbers": str(info.get("numbers") or ""),
            "window": str(info.get("window") or ""), "line": line}


def pause_text(p: dict | None, raw: bool = False) -> str:
    """`Paused: week usage over 90%. Resuming Tue 19:00.` (T-377: what + when it ends); "" when not paused.
    `raw=True` keeps the time token (stored or dashboard text); the default shows local time."""
    if not isinstance(p, dict):
        return ""
    by = p.get("by") or "usage_pause"
    text = reason.short("paused" if by == "you" else by, window=p.get("window") or "", line=p.get("line"),
                        until=times.token(p.get("until")), stop=True)
    return text if raw else times.localize(text)


def pause_detail(p: dict, raw: bool = False) -> str:
    """The long form with the numbers, for the tooltip and the details panel:
    `Paused by week pacing (week 79% used, 69% passed, +10): resuming at Sun 14:55`."""
    by = p.get("by") or "usage_pause"
    if by == "you":
        return f"{LABEL['you']}: {YOU_HINT}"
    text = LABEL.get(by, LABEL["usage_pause"])
    if p.get("numbers"):
        text += f" ({p['numbers']})"
    when = times.token(p.get("until"))
    text = f"{text}: resuming at {when}" if when else text
    return text if raw else times.localize(text)


def earliest(pauses: list[dict | None]) -> dict | None:
    """The shared pause of several projects: None unless every one is paused; the earliest usage pause end wins."""
    if not pauses or any(p is None for p in pauses):
        return None
    usage = sorted((p for p in pauses if p["by"] != "you" and p.get("until")), key=lambda p: p["until"])
    return usage[0] if usage else pauses[0]


def overview_pause(sp: dict, projects: list[dict]) -> dict | None:
    """The shared pause (T-365): the supervisor's own record, else (old state.json) built from every project's
    `paused_until`; a project paused by you has no `paused_until`, so that case stays with `speed.paused`."""
    if isinstance(sp.get("pause"), dict):
        return sp["pause"]
    now = dt.datetime.now(dt.timezone.utc)
    try:
        ends = [dt.datetime.fromisoformat(p.get("paused_until") or "") for p in projects]
    except ValueError:
        return None
    if projects and all(e > now for e in ends) and not all(p.get("paused") for p in projects):
        return {"by": "usage_pause", "cause": "usage_pause", "until": min(ends).isoformat(), "numbers": ""}
    return None
