"""Sentences the modules behind `koi approve` and `koi delete todo` share."""
from __future__ import annotations

import sys


def nothing_to_approve(ticket: str, item: str, instead: str) -> int:
    """The answer of `koi approve` for a row that only informs. Returns the exit code."""
    print(f"koi: nothing to approve; {instead}; to take it off the list: koi delete todo {ticket} {item}", file=sys.stderr)
    return 1
