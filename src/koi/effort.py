"""Thinking effort of a run: the levels, the default per role and ticket size, and the choice. Pure functions.

`default` passes no `--effort`, so Claude thinks as in an interactive session. koi lowers it where quality does not
need it and raises it only where a wrong answer costs a whole rework."""

from __future__ import annotations

from koi.role_defaults import ROLES

DEFAULT = "default"
LOWER = ("low", "medium")
RAISED = ("high", "xhigh", "max")
LEVELS = (DEFAULT, *LOWER, *RAISED)
SIZES = ("small", "medium", "large")
BUG = "bug"  # extra row of the roles that investigate a bug; used instead of the size for `kind: bug`
BUG_ROLES = ("builder",)


def default_table() -> dict[str, dict[str, str]]:
    """role -> ticket size (or `bug`) -> level."""
    table = {role: {"small": "low", "medium": DEFAULT, "large": DEFAULT} for role in ROLES}
    table["resolver"] = dict.fromkeys(SIZES, DEFAULT)  # a conflict is not easier because the ticket is small
    table["architect"] = dict.fromkeys(SIZES, DEFAULT)  # it judges the whole code, whatever the ticket's size
    for role in BUG_ROLES:  # planning large ideas and finding root causes
        table[role].update({"large": "high", BUG: "high"})
    return table


def row_key(role: str, complexity: str, bug: bool) -> str:
    """The row of the role's table that applies to a ticket."""
    return BUG if bug and role in BUG_ROLES else complexity


def pick(role: str, complexity: str, *, bug: bool = False, sensitive: bool = False, escalated: bool = False) -> str:
    """The level of a run. Sensitive tickets and escalated runs never think less than the default."""
    level = default_table().get(role, {}).get(row_key(role, complexity, bug), DEFAULT)
    return DEFAULT if level in LOWER and (sensitive or escalated) else level


def flag(level: str | None) -> str:
    """The value for `--effort`; "" = pass nothing."""
    return "" if level in (None, DEFAULT) else level
