"""Why koi is paused, as one sentence. Pure helpers, no engine imports.

A pause is either manual (`store["paused"] == "1"`) or a usage pause (`store["paused_until"]` in the future, with its
cause kept in `store["pause_info"]` as JSON). `pause_state` reads both from a store; `pause_text` is the one sentence
that `koi status`, `koi get tickets`, `/api/queue`, `/api/overview` and the dashboard show.
"""
from __future__ import annotations

import datetime as dt

from koi import pause_check, reason, times

LABEL = {"you": "Paused by you", "week_pace": "Paused by week pacing", "session_pace": "Paused by session pacing",
         "usage_line": "Paused by the usage limit", "unknown_usage": "Paused: koi cannot read your usage",
         "api_cap": "Paused by the API budget", "usage_pause": "Paused for usage"}
YOU_HINT = "resume with koi resume or Resume on the board"
TOOL_LABEL = {"week_pace": "Paused by {} week pacing", "session_pace": "Paused by {} session pacing",
              "usage_line": "Paused by the {} usage limit", "unknown_usage": "Paused: koi cannot read your {} usage",
              "usage_pause": "Paused for {} usage"}  # when the pause names the tool whose gate caused it
USAGE_CAUSES = tuple(k for k in LABEL if k != "you")


def tool_name(tool: str) -> str:
    """A tool's name inside a sentence."""
    return "Claude" if tool == "claude" else tool


def claude_pause_tool(cfg) -> str | None:
    """The tool a pause by Claude's gate names: "claude" when the project also uses other AI tools, which go on.
    None in a claude-only project: there the pause stops everything and the name says nothing."""
    from koi.image_tools import config_tools  # lazy: keeps this module light
    return "claude" if set(config_tools(cfg)) - {"claude", "command", "human"} else None


def info_of_gate(gate, until: dt.datetime, tool: str | None = None, hit: bool = False) -> dict:
    """The record stored with `paused_until` from the budget gate that caused the pause (None gate: unknown cause).
    `tool`: the tool whose gate it is, when the sentence should name it. `hit`: a run was refused, so the pause may
    know more than the gate (see `pause_check`)."""
    from koi.budget import CAUSE_OF_KIND  # lazy: keeps this module light
    cause = getattr(gate, "cause", "") or CAUSE_OF_KIND.get(getattr(gate, "kind", "") or "", "") or "usage_pause"
    return {"cause": cause, "numbers": str(getattr(gate, "numbers", "") or ""),
            "reason": str(getattr(gate, "reason", "") or ""), "window": str(getattr(gate, "window", "") or ""),
            "line": getattr(gate, "line", None),
            "until": until.astimezone(dt.timezone.utc).isoformat(), **({"tool": tool} if tool else {}),
            **({"hit": True, "used": pause_check.used(gate)} if hit else {})}


def renewed(info: dict, until: dt.datetime, gate, now: dt.datetime) -> tuple[dt.datetime, dict]:
    """The end and record of a usage pause that goes on, taken from `gate` (a newer reading, still no room).
    A refused run knows more than `/usage`: its pause keeps `hit` and the `used` values of its start, and never
    ends earlier."""
    end = gate.resume_at if gate.resume_at and gate.resume_at > now else until
    hit = bool(info.get("hit"))
    new = info_of_gate(gate, max(end, until) if hit else end, info.get("tool"))
    if hit:
        new.update(hit=True, used=info.get("used") or {})
    return dt.datetime.fromisoformat(new["until"]), new


def pause_state(store, now: dt.datetime | None = None) -> dict | None:
    """`{"by", "cause", "until", "numbers", "window", "line"}` (and `"tool"` when stored) while koi is paused (manual first, then a usage pause), else None.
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
    info = pause_check.stored_info(store)
    cause = info.get("cause") if info.get("cause") in USAGE_CAUSES else "usage_pause"
    line = info.get("line") if isinstance(info.get("line"), int) else None
    return {"by": cause, "cause": cause, "until": until.isoformat(), "numbers": str(info.get("numbers") or ""),
            "window": str(info.get("window") or ""), "line": line,
            **({"tool": str(info["tool"])} if info.get("tool") else {})}


def pause_text(p: dict | None, raw: bool = False) -> str:
    """`Paused: week usage over 90%. Resuming Tue 19:00.` (what + when it ends); "" when not paused.
    `raw=True` keeps the time token (stored or dashboard text); the default shows local time."""
    if not isinstance(p, dict):
        return ""
    by = p.get("by") or "usage_pause"
    text = reason.short("paused" if by == "you" else by, window=p.get("window") or "", line=p.get("line"),
                        until=times.token(p.get("until")), stop=True,
                        tool=tool_name(p["tool"]) if p.get("tool") else "")
    return text if raw else times.localize(text)


def pause_detail(p: dict, raw: bool = False) -> str:
    """The long form with the numbers, for the tooltip and the details panel:
    `Paused by week pacing (week 79% used, 69% passed, +10): resuming at Sun 14:55`."""
    by = p.get("by") or "usage_pause"
    if by == "you":
        return f"{LABEL['you']}: {YOU_HINT}"
    text = LABEL.get(by, LABEL["usage_pause"])
    if p.get("tool") and by in TOOL_LABEL:
        text = TOOL_LABEL[by].format(tool_name(p["tool"]))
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
    """The shared pause: the supervisor's own record, else (old state.json) built from every project's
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
