"""Opening kAI and waiting for its chat: what `koi chat`, `koi init` and the dashboard's setup requests share."""
from __future__ import annotations

import time
from typing import Callable

from koi import config as config_mod
from koi import executors
from koi.kai import CONTAINER, container

WAIT_S = 10.0  # how long a fresh container gets to open its session
POLL_S = 0.25


def needs_claude(tool: str) -> str | None:
    """Why kAI is not opened for a new project on `tool`: kAI runs on Claude, and somebody who uses another tool gets
    it only with a Claude credential already set, never as a Claude login."""
    if tool == executors.DEFAULT:
        return None
    try:
        found = container.credential(config_mod.load_global()) is not None
    except (RuntimeError, ValueError, OSError):
        found = False
    return None if found else f"it runs on Claude, and this project uses {tool}"


def why_stopped() -> str:
    """One sentence for a container that is not running any more. Its log only has file names, no content."""
    if container.running() is None:
        return "kAI was stopped (by `koi down`, or to start again with new settings). `koi chat` opens it again."
    said = [ln.removeprefix("koi-kai: ") for ln in container.log_lines() if ln.startswith("koi-kai: ")]
    guard = next((ln for ln in said if "must be hidden" in ln), None)
    if guard:
        return (f"kAI's secrets guard stopped it: {guard}. Run `koi chat` again: koi hides the files again and "
                "the chat continues.")
    return (f"kAI stopped by itself{': ' + said[-1] if said else ''}. `docker logs {CONTAINER}` shows more; "
            "`koi chat` starts it again.")


def wait_for_session() -> str | None:
    """None when the session is there, else what went wrong."""
    end = time.monotonic() + WAIT_S
    while not container.has_session():
        if not container.running():
            return why_stopped()
        if time.monotonic() >= end:
            return f"kAI runs, but its terminal did not open within {WAIT_S:.0f} seconds. See `docker logs {CONTAINER}`."
        time.sleep(POLL_S)
    return None


def start(building: Callable[[], None]) -> None:
    """Start kAI and wait for its session. Raises RuntimeError, ValueError or OSError with the reason."""
    container.check_docker()
    container.ensure(building=building)
    problem = wait_for_session()
    if problem:
        raise RuntimeError(problem)
