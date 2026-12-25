"""Command handler: koi chat. Starts kAI's container when needed and attaches this terminal to its session."""
from __future__ import annotations

import sys

from koi.kai import container, opening

BUILDING = "Building kAI's image (the first time and after a koi update; this can take a few minutes) ..."
LEAVE = "Opening kAI. To leave: /exit, or Ctrl-b then d while it works. `koi chat` continues the chat."


def _error(text: str) -> None:
    print(f"koi: {text}", file=sys.stderr)


def in_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def start() -> None:
    """Start kAI and wait for its session. Raises RuntimeError, ValueError or OSError with the reason."""
    opening.start(building=lambda: print(BUILDING, flush=True))


def connect() -> int:
    """Attach this terminal until the user leaves; docker's exit code."""
    print(LEAVE, flush=True)
    code = container.attach()
    if not container.running():
        _error(opening.why_stopped())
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
