"""A passing outage of a tool's AI service (T-516): tell it from a ticket's own failure and wait it out. No AI.

`found` reads one ended run. The wait holds the tool, not the ticket: `store["outage:<tool>"]` has the failures in a row,
the time its runs may start again and the newest run the outage may have hit. It grows like the Docker gate's
(`runner_health.delay`). `engine_parts/gate.py` acts on it."""

from __future__ import annotations

import datetime as dt
import json
import re

from koi import pause, runner_health
from koi.executors import Usage

# The words of tools that report no HTTP status, and of a request that got no answer. A certificate problem
# ("Unable to connect to API: SSL certificate ...") does not pass by itself, so it stays an ordinary failure.
_WORDS = re.compile(r"overloaded|service (?:is )?(?:temporarily )?unavailable|connection error|unable to connect to api", re.I)
_LASTING = re.compile(r"\bssl\b|certificate", re.I)
_ANSWERED = ("success", "needs_human")  # the agent finished its job before the service failed


def found(stats: Usage, result: dict) -> bool:
    """The run ended because the AI service was overloaded or could not be reached. The caller has already ruled out a
    usage limit and a missing login."""
    if not stats.is_error or stats.subtype == "error_max_turns" or result.get("status") in _ANSWERED:
        return False
    if stats.api_status:
        return stats.api_status >= 500
    text = f"{stats.api_error or ''} {stats.text}"
    return bool(_WORDS.search(text)) and not _LASTING.search(text)


def _load(store, tool: str) -> dict:
    try:
        data = json.loads(store.get(f"outage:{tool}") or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _until(state: dict) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(state.get("until") or "")
    except (TypeError, ValueError):
        return None


def note(store, tool: str, run_id: int, newest: int, now: dt.datetime) -> tuple[dt.datetime, bool]:
    """A run ended on an outage: (when the tool's runs may start again, True for the first run of this outage).
    `newest`: the newest run started so far. Runs that were already going when the wait began belong to the same
    failure, so they do not make it longer."""
    state, until = _load(store, tool), None
    failures = int(state.get("failures") or 0)
    if failures and run_id <= int(state.get("newest") or 0):
        until = _until(state)
    else:
        failures += 1
    if until is None or until <= now:
        until = now + runner_health.delay(failures - 1)
    store.set(f"outage:{tool}", json.dumps({"failures": failures, "until": until.isoformat(), "newest": newest}))
    return until, not state


def held_until(store, tool: str, now: dt.datetime) -> dt.datetime | None:
    """When the tool's runs may start again, or None when no outage holds it."""
    until = _until(_load(store, tool))
    return until if until and until > now else None


def clear(store, tool: str) -> bool:
    """A run of the tool ended without an outage: forget it. True when there was one."""
    if not store.get(f"outage:{tool}"):
        return False
    store.set(f"outage:{tool}", None)
    return True


def text(tool: str) -> str:
    """The clause every surface shows for the wait."""
    return f"the AI service of {pause.tool_name(tool)} does not answer"
