"""The one-sentence headline of what stops or slows koi, and when it ends (T-377). Pure, no I/O, no imports.

Shape: `<what>. <when it ends>.`, e.g. `Paused: week usage over 90%. Resuming Tue 19:00.` or
`1 of 2 agents: week usage ahead of pace. Full speed when it catches up.` One reason only, never a number that is not
the cause, never nested parentheses. The details (percentages, both windows, settings) stay in `koi get usage`, the
dashboard speed panel and its tooltip. `koi status`, the dashboard and the queue all show this string.
"""
from __future__ import annotations

MAX_LEN = 80  # a headline never needs more
PACE = ("week_pace", "session_pace")


def _noun(window: str, cause: str, tool: str = "") -> str:
    w = window if window in ("session", "week") else "session" if cause == "session_pace" else "week" if cause == "week_pace" else ""
    return " ".join(x for x in (tool, w, "usage") if x)


def _what(cause: str, window: str, line, stop: bool, tool: str = "") -> str:
    """The cause as a clause: `week usage over 90%` (stopped) or `week usage near the 90% line` (slowed)."""
    noun = _noun(window, cause, tool)
    limit_of = f"{tool} usage" if tool else "usage"
    if cause in PACE:
        return f"{noun} ahead of pace"
    if cause in ("usage_line", "usage_pause"):
        if (cause == "usage_pause" and not window) or not isinstance(line, int) or isinstance(line, bool):
            return f"{limit_of} limit reached" if stop else f"{limit_of} limit near"
        return f"{noun} over {line}%" if stop else f"{noun} near the {line}% line"
    if cause == "unknown_usage":
        return f"koi cannot read your {limit_of}"
    if cause == "api_cap":
        return "API budget reached"
    return "usage limit reached"


def short(cause: str, *, window: str = "", line=None, until: str = "", running=None, mx=None,
          stop: bool = False, same_file: int = 0, ready: int = 0, tool: str = "") -> str:
    """The headline for `cause` (paused | week_pace | session_pace | usage_line | unknown_usage | api_cap | usage_pause |
    same_file_cap | held | no_work | full). `stop` = koi starts nothing (a pause or an allowed-0 gate); `until` is the
    local time text when it ends ("Tue 19:00"), "" when unknown; `tool` = the name of the tool whose gate it is, if the
    sentence should say it ("Claude week usage ahead of pace")."""
    agents = f"{running} of {mx} agents" if isinstance(running, int) and isinstance(mx, int) else ""
    pre = f"{agents}: " if agents else ""
    if cause == "paused":
        return "Paused by you."
    if cause == "full":
        return f"Full speed: {agents}." if agents else "Full speed."
    if cause == "same_file_cap":
        n = int(same_file or 0)
        return f"{pre}{n} ticket{'s wait' if n != 1 else ' waits'} for files in use."
    if cause == "held":
        n = int(ready or 0)
        return f"{pre}{n} ready ticket{'s wait' if n != 1 else ' waits'}. See koi get tickets."
    if cause == "no_work":
        return f"{pre}no ready work." if pre else "No ready work."
    if cause == "usage_pause" and not window:
        text = f"Paused for {_noun('', cause, tool)}."
        return f"{text} Resuming {until}." if until else text
    what = _what(cause, window, line, stop, tool)
    if stop:
        if cause == "unknown_usage":
            return f"Paused: {what}."
        return f"Paused: {what}. Resuming {until}." if until else f"Paused: {what}."
    if cause == "unknown_usage":
        return f"{pre}{what}."
    back = "Full speed when it catches up." if cause in PACE else \
        "Full speed after the budget resets." if cause == "api_cap" else "Full speed after it resets."
    return f"{pre}{what}. {back}"


def limit(main: dict, running=None, mx=None) -> str:
    """The headline of a limit that holds tickets (`limit_reasons.summary`), e.g. `3 of 5 agents: role limits, 5 tickets
    wait.` The numbers and the setting stay in the queue's Waiting list and in `speed.detail`."""
    code, n = main.get("code"), int(main.get("count") or 0)
    if main.get("headline"):  # a budget slow-down: the sentence koi status shows for it
        return str(main["headline"])
    if code == "same_files":
        return short("same_file_cap", running=running, mx=mx, same_file=n)
    pre = f"{running} of {mx} agents: " if isinstance(running, int) and isinstance(mx, int) else ""
    if code in ("no_slot", "agents_total"):
        return f"{pre}all slots are busy." if pre else "All agent slots are busy."
    label = str(main.get("label") or code or "a limit")
    if not label.startswith("Docker"):
        label = label[:1].lower() + label[1:]
    wait = f", {n} ticket{'s wait' if n != 1 else ' waits'}" if n else ""
    return f"{pre}{label}{wait}." if pre else f"{label[:1].upper()}{label[1:]}{wait}."
