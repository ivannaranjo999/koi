"""The short words and bars of koi's glance look: one source for the terminal, the dashboard and Telegram (T-486).

Pure: no I/O, no AI. The owner approved the word list and the bar rules in docs/glance.md; change that page first.
The caller prints the number next to every bar."""

from __future__ import annotations

from typing import Any

CELLS = 20  # cells of a usage bar, without the time mark
MAX_SLOTS = 8  # more agent slots than this are shown as the number alone

WORDS = {
    "paused": "paused", "docker_gate": "no docker", "usage_gate": "usage", "tool_gate": "tool budget",
    "ai_outage": "AI service",
    "agents_total": "agents busy", "no_slot": "agents busy", "usage_slow": "usage", "mcp_wait": "MCP",
    "start_retry": "retry", "role_limit": "role limit", "resolver_reserved": "resolver", "wip_full": "merge queue",
    "depends_on": "other ticket", "plan_ahead": "planned enough", "same_files": "same files", "pingpong": "same files",
    "image_rebuild": "image build", "ticket_budget": "budget", "check_running": "checking", "check_slot": "check queue",
    "check_waiting": "check queue", "check_retry": "check retry", "check_lane": "same files", "no_role": "no agent",
    "merge_lane": "merge queue", "merge_check": "verifying", "parked_resolver": "resolver",
    "ships_with": "other ticket", "approval": "you: OK", "auto_merge_off": "you: merge", "merge_retry": "merge retry",
    "no_branch": "no branch", "release_wait": "release", "release_failed": "release failed",
    "release_merge_in_flight": "merging",
    "landing": "landing", "merging": "merging",  # merge queue stages with no queue code
}
_FREE_SLOT = ("no_slot", "agents_total")
_WAIT_LABELS = {"usage_slow": "paced", "check_running": "check queue", "merge_check": "merge queue"}
CAUSE_WORDS = {"week_pace": "week pace", "session_pace": "session pace", "usage_line": "usage line",
               "unknown_usage": "usage ?", "api_cap": "spend cap", "paused": "paused", "same_file_cap": "same files",
               "no_work": "no work", "full": "full speed", "held": "waiting", "usage_pause": "usage"}
STAGE_WORDS = {"backlog": "plan", "in_progress": "build", "review": "review", "testing": "test", "approve": "your OK",
               "ready_to_merge": "merge"}  # a custom stage uses its own title
SYMBOLS = {"on": ("●", "*"), "off": ("‖", "="), "you": ("!", "!"), "failed": ("✗", "x"), "ok": ("✓", "+"),
           "now": ("▸", ">"), "waits": ("·", ".")}  # (UTF-8, ASCII); always printed next to a word
# Codes whose `data` names the blocking tickets. Two or more ids are shown only where the ticket is the reason
# itself; for shared files several holders are the word "same files".
_IDS_OF = {"depends_on": "deps", "ships_with": "partners", "same_files": "holders", "check_lane": "waits_for"}
_ALWAYS_IDS = ("depends_on", "ships_with")
STATES = ("ok", "slow", "stop")
# Codes of `run_warnings`: a running agent that may be stuck; worst first.
RUN_WARNINGS = {"no_output": "no output", "same_command": "looping", "errors": "many errors", "blocked": "refused",
                "no_change": "no change"}


def symbol(name: str, unicode: bool = True) -> str:
    """The symbol of a meaning in `SYMBOLS`."""
    return SYMBOLS[name][0 if unicode else 1]


def _blockers(code: str, reason: Any) -> list[str]:
    data = reason.get("data") if isinstance(reason, dict) else getattr(reason, "data", None)
    ids = data.get(_IDS_OF.get(code, "")) if isinstance(data, dict) else None
    return [str(x) for x in ids if x] if isinstance(ids, (list, tuple)) else []


def word(code: str, reason: Any = None) -> str:
    """The short word of a wait code. `reason` (a `queue.Reason` or its dict) lets the blocking ticket replace the
    word: `T-461`, `T-461 +2`. An unknown code gives its `CodeInfo` title, never an error."""
    code = str(code or "")
    ids = _blockers(code, reason)
    if len(ids) == 1 or (ids and code in _ALWAYS_IDS):
        return ids[0] + (f" +{len(ids) - 1}" if len(ids) > 1 else "")
    if code in WORDS:
        return WORDS[code]
    if code.startswith("status:"):
        return "you"
    from koi.queue import info  # lazy: queue imports this module
    return info(code).title


def warning_word(warnings: list[dict[str, Any]]) -> str:
    """The short word after a running agent koi warns about (`run_warnings`): the worst sign, `looping +1` for more."""
    codes = [str(w.get("code") or "") for w in warnings]
    if not codes:
        return ""
    first = next((c for c in RUN_WARNINGS if c in codes), codes[0])
    return RUN_WARNINGS.get(first, first.replace("_", " ")) + (f" +{len(codes) - 1}" if len(codes) > 1 else "")


def wait_label(code: str, reason: Any = None) -> str:
    """The tag of a board card that waits: `waiting for a free slot`, `waiting · paced`, `waiting · T-461`,
    `waiting for you: merge`. For a ticket that does not run: a check or merge koi counts as started then waits for
    a free worker."""
    if code in _FREE_SLOT:
        return "waiting for a free slot"
    text = _WAIT_LABELS.get(code) or word(code, reason)
    return f"waiting for {text}" if text.startswith("you") else f"waiting · {text}"


def line_word(stage: str, blocked: list | None = None) -> str:
    """The short word of a merge queue row (`merge_queue.stage`); a ticket it waits for replaces the word."""
    ids = [str(x) for x in blocked or [] if x]
    if ids:
        return ids[0] + (f" +{len(ids) - 1}" if len(ids) > 1 else "")
    code = {"waiting_check": "check_slot", "checking": "check_running", "waiting_merge": "merge_lane"}.get(stage, stage)
    return WORDS.get(code) or code.replace("_", " ")


def alert(a: dict[str, Any], words: int = 7) -> dict[str, Any]:
    """A health alert (`{key, text, severity}`) with `name` and a short `fact` for its one line; `text` stays whole."""
    kind, _, rest = str(a.get("key") or "").partition(":")
    name = (f"{kind} {rest}" if kind == "deploy" else rest or kind).replace("_", " ")
    fact = str(a.get("text") or "").split(" (fix:")[0]
    head, sep, tail = fact.partition(": ")
    fact = (tail if sep else head).split()
    return {**a, "name": name, "fact": " ".join(fact[:words]) + ("..." if len(fact) > words else "")}


def cause_word(cause: str) -> str:
    """The short word of a `speed_info` cause; a held limit is a queue code and uses that code's word."""
    return CAUSE_WORDS.get(str(cause or "")) or word(cause)


def window_state(window: dict[str, Any], stop_at: float = 100, slow_at: float = 100, paced: bool = True) -> str:
    """`ok` (full speed), `slow` (fewer agents) or `stop` (no new agent) for one row of `budget.windows_info`; `?`
    when its usage is unknown. Same rules as `SubscriptionBudget._gate`, for this window alone.

    `stop_at`, `slow_at`: the used % of the reserve line and of the slow-down line before it; `paced`: `billing.pace`
    covers this window. A row that already has a `state` keeps it: only the budget knows the settings. The defaults
    serve rows of an older koi, which have no `state`."""
    if window.get("state") in STATES:
        return window["state"]
    pct, ahead = window.get("pct"), window.get("ahead")
    if pct is None:
        return "?"
    if pct >= stop_at:
        return "stop"
    if paced and ahead is not None:  # pacing replaces the slow-down line
        return "ok" if ahead <= (window.get("full") or 0) else "slow" if ahead <= (window.get("slow") or 0) else "stop"
    if pct >= slow_at or (paced and window.get("name") == "session" and not window.get("resets")
                          and pct > (window.get("full") or 0)):
        return "slow"  # a session above the margin without a reset time cannot be paced: koi plays safe
    return "ok"


def _cells(pct: float, width: int) -> int:
    return int(pct * width / 100 + 0.5)


def _clamp(pct: float) -> float:
    return min(100.0, max(0.0, float(pct)))


def bar(pct: float | None, passed: float | None = None, width: int = CELLS, unicode: bool = True) -> str:
    """`███|████░░░░░░░░░░░░░`: used % with a mark for the % of time passed, always the same length. Without `passed`
    there is no mark but a space after the bar. ASCII: `[###|####-------------]`."""
    used = _clamp(pct or 0)
    n = _cells(used, width)
    if 0 < used < 100:  # a little use shows, and only 100% looks full
        n = max(1, min(width - 1, n))
    full, free = ("█", "░") if unicode else ("#", "-")
    cells, end = full * n + free * (width - n), ""
    if passed is None:
        end = " "
    else:
        at = _cells(_clamp(passed), width)
        cells = f"{cells[:at]}|{cells[at:]}"
    return (cells if unicode else f"[{cells}]") + end


def slots(running: int, maximum: int | None, unicode: bool = True) -> str:
    """The agent slots, busy ones first, with their number: `■□ 1/2`. Many slots or an unknown limit: the number alone."""
    running = max(0, int(running or 0))
    if not maximum or maximum < 0:
        return str(running)
    number = f"{running}/{maximum}"
    if maximum > MAX_SLOTS:
        return number
    busy, free = ("■", "□") if unicode else ("#", "-")
    n = min(running, maximum)
    return f"{busy * n}{free * (maximum - n)} {number}"
