"""Command handler: koi chat. Starts kAI's container when needed and attaches this terminal to its session."""
from __future__ import annotations

import sys
import time

from koi.kai import CONTAINER, container

WAIT_S = 10.0  # how long a fresh container gets to open its session
POLL_S = 0.25
BUILDING = "Building kAI's image (the first time and after a koi update; this can take a few minutes) ..."
LEAVE = "Opening kAI. To leave: /exit, or Ctrl-b then d while it works. `koi chat` continues the chat."


def _error(text: str) -> None:
    print(f"koi: {text}", file=sys.stderr)


def in_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _why_stopped() -> str:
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


def _wait_for_session() -> str | None:
    """None when the session is there, else what went wrong."""
    end = time.monotonic() + WAIT_S
    while not container.has_session():
        if not container.running():
            return _why_stopped()
        if time.monotonic() >= end:
            return f"kAI runs, but its terminal did not open within {WAIT_S:.0f} seconds. See `docker logs {CONTAINER}`."
        time.sleep(POLL_S)
    return None


def start() -> None:
    """Start kAI and wait for its session. Raises RuntimeError, ValueError or OSError with the reason."""
    container.check_docker()
    container.ensure(building=lambda: print(BUILDING, flush=True))
    problem = _wait_for_session()
    if problem:
        raise RuntimeError(problem)


def connect() -> int:
    """Attach this terminal until the user leaves; docker's exit code."""
    print(LEAVE, flush=True)
    code = container.attach()
    if not container.running():
        _error(_why_stopped())
    return code


def cmd_chat(args) -> int:
    if not in_terminal():
        _error("`koi chat` needs a terminal")
        return 2
    try:
        start()
        return connect()
    except (RuntimeError, ValueError, OSError) as e:
        _error(str(e))
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
