"""Signs that a running agent goes in circles or hangs, found without AI (T-523). koi only warns: it never stops the
agent, because these signs are sometimes right for good work.

Pure: the rules and every sentence about them; the short words are in `koi.glance`. `koi.engine_parts.run_watch` applies
the rules and saves the result under one state key, `KEY`; every surface reads it from there with `saved` and `of_run`."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from koi import feed_words
from koi.feed import PHASES, Feed
from koi.feed_words import Action

KEY = "run_warnings"  # {run id: {size, grown_at, edits, edited_at, seen, warnings: [{code, text, since}], told}}
RECENT, SAME = 10, 3  # the same command SAME times among the last RECENT actions
FINISHED, FAILED = 8, 5  # FAILED of the last FINISHED answered actions
REFUSED = 2
COMMAND = 60  # characters of a command shown in a sentence
CLOSING = (PHASES["commit"], PHASES["handoff"])  # phases in which no file has to change any more

_CD = re.compile(r"^cd\s+\S+\s*(?:&&|;)\s*")
_TAGS = re.compile(r"</?tool_use_error>")
# How the agent tools say that a call was refused, from the start of the answer. The `Permission denied` of a program
# is an ordinary error, and so is one of these sentences somewhere in the output of a command.
_REFUSAL = re.compile(
    r"(?:Error: )?(?:"
    r"Claude requested permissions? to .{1,2000}?but you haven't granted it yet"
    r"|Permission to use .{1,2000}? has been denied"
    r"|Permission for this tool use was denied"
    r"|This (?:Bash )?command (?:requires approval|contains multiple operations.{0,200}? requires? approval)"
    r"|MCP tool call requires approval"
    r"|[^\n]{1,2000}? was blocked\. For security, Claude Code may only"
    r"|Permission denied and could not request permission from user"  # Copilot CLI
    r"|Tool execution denied by policy"  # Gemini CLI
    r")", re.S)


@dataclass(frozen=True)
class Limits:
    """Minutes; 0 = the rule is off."""
    quiet_min: int = 0
    no_change_min: int = 0


def refused(action: Action) -> bool:
    """The tool did not run this call because it was not allowed to."""
    if not action.error or len(action.raw) < 2:  # raw: the call, then the answer of one that failed
        return False
    return bool(_REFUSAL.match(_TAGS.sub("", action.raw[-1]).strip()))


def _command(action: Action, clean: Callable[[str], str]) -> str:
    """What the call runs, for a sentence: the command itself, or the feed's words for another tool."""
    text = clean(action.raw[0]) if action.shell and action.raw else feed_words.sentence(action)
    return feed_words.clip(_CD.sub("", text.strip()), COMMAND)


def edits(feed: Feed) -> int:
    """How often the agent changed a file of the project."""
    return sum(1 for a in feed.actions if a.phase == "edit" and a.done and not a.error)


def _repeated(actions: list[Action], clean: Callable[[str], str]) -> str:
    """The command the agent runs again and again since its last edit; running the tests after an edit is normal work."""
    seen: dict[str, list[Action]] = {}
    for a in actions[-RECENT:]:
        if a.kind == "edit" and not a.error:
            seen.clear()
        elif a.shell and a.raw:
            seen.setdefault(a.raw[0].strip(), []).append(a)
    most = max(seen.values(), key=len, default=[])
    return f"Same command {len(most)} times, no edit between: {_command(most[0], clean)}" if len(most) >= SAME else ""


def from_feed(feed: Feed, clean: Callable[[str], str] = str) -> dict[str, Any]:
    """What only the transcript tells, as plain data to keep until it grows again: `found` = its warnings, `open` = the
    call that still runs, `closing` = the agent commits or writes its handoff. `clean` hides secrets in a command."""
    finished = [a for a in feed.actions if a.done][-FINISHED:]
    failed, denied = sum(a.error for a in finished), sum(map(refused, feed.actions))
    found = {
        "same_command": _repeated(feed.actions, clean),
        "errors": f"{failed} of the last {len(finished)} steps failed" if failed >= FAILED else "",
        "blocked": f"{denied} tool calls refused: no permission" if denied >= REFUSED else "",
    }
    pending = [a for a in feed.actions if a.pending]
    return {"found": [{"code": c, "text": t} for c, t in found.items() if t],
            "open": _command(pending[-1], clean) if pending else "", "closing": feed.phase in CLOSING}


def from_clock(seen: dict[str, Any], quiet_s: float, unchanged_s: float, writes: bool, limits: Limits) -> list[dict]:
    """The two rules about time. `seen`: the last `from_feed`; seconds since the transcript grew and since the agent
    changed a file; `writes`: the role writes code."""
    out = []
    if limits.quiet_min and quiet_s >= limits.quiet_min * 60:
        running = f", still running: {seen['open']}" if seen.get("open") else ""
        out.append({"code": "no_output", "text": f"No output for {int(quiet_s // 60)} min{running}"})
    if limits.no_change_min and writes and not seen.get("closing") and unchanged_s >= limits.no_change_min * 60:
        out.append({"code": "no_change", "text": f"No file changed for {int(unchanged_s // 60)} min"})
    return out


def saved(store: Any) -> dict[str, dict]:
    """Run id (text) -> what the watcher keeps about it; empty when there is nothing or it cannot be read."""
    try:
        data = json.loads(store.get(KEY) or "{}")
    except ValueError:
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def of_run(state: dict[str, dict], run_id: Any) -> list[dict]:
    """The warnings of one run from `saved`: `{code, text, since}`."""
    return (state.get(str(run_id)) or {}).get("warnings") or []


def event_text(run: Any, text: str) -> str:
    """The whole message of the event log and the console."""
    return (f"{run['ticket_id']}: {run['role']} run {run['id']} may be stuck. {text}. koi lets it go on; "
            f"look with `koi logs {run['id']}`, stop it with `koi pause {run['ticket_id']}`.")
