"""Hide secrets in text of a run that koi copies out of its run folder (T-284). No AI, no store.

The transcript itself stays as it is. What koi copies from it reaches the board and the next agent, so `cleaner` hides
the values koi knows (its own secrets and those of MCP servers) and, for values it cannot know, what a dump of an
environment or a `.env` file looks like."""
from __future__ import annotations

import re
from typing import Any, Callable

from koi.deploy_process import redact

# NAME=value, export NAME="value", "NAME": "value"; `TOKEN(?!S)` leaves limits such as MAX_TOKENS=4000 readable
_ASSIGNED = re.compile(
    r"""\b([A-Z0-9_]{0,80}(?:TOKEN(?!S)|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL)[A-Z0-9_]{0,80}"""
    r"""\\?["']?[ \t]*[=:][ \t]*)(?!\*\*\*)"""  # already hidden: stays as it is
    r"""(?:\\"(?:(?!\\").)*(?:\\")?|"(?:\\.|[^"\\\n])*"?|'[^'\n]*'?|\S+)""")
_URL_PASSWORD = re.compile(r"(://[^\s/:@]*:)[^\s/@]+@")


def hide_assigned(text: str) -> str:
    """Hide values given to a name that says it is a secret, and passwords inside URLs."""
    return _URL_PASSWORD.sub(r"\1***@", _ASSIGNED.sub(r"\1***", text))


def known_values(cfg: Any) -> tuple[str, ...]:
    """The secret values this project's runs can get: koi's own and those the MCP servers name."""
    names = {n for s in cfg.mcp.parsed().values() for n in (*s.secret_env, *s.secret_headers.values())}
    return (*cfg.secrets.values(), *(v for n in names if (v := cfg.secret(n))))


def cleaner(cfg: Any) -> Callable[[str], str]:
    values = known_values(cfg)
    return lambda text: hide_assigned(redact(text, values))
