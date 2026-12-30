"""What the commands of MCP servers and skills share: how they stop with an error, and which level (`-p NAME` or the machine) they edit."""
from __future__ import annotations

import sys

from koi import config as config_mod


def fail(msg: str) -> SystemExit:
    """Print the error; the caller raises what this returns."""
    print(f"koi: {msg}", file=sys.stderr)
    return SystemExit(1)


def scope(args) -> tuple[str, str | None]:
    """("project", NAME) with -p, else ("global_default", None) = machine-wide."""
    name = getattr(args, "project", None)
    if name:
        if not config_mod.exists(name):
            raise fail(f"no project named {name!r} (run `koi init`)")
        return "project", name
    return "global_default", None
