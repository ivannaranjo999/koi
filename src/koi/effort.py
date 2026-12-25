"""Thinking effort of a run (T-393): the levels, the default per role and ticket size, and the choice. Pure functions.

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
BUG_ROLES = ("planner", "builder")


def default_table() -> dict[str, dict[str, str]]:
    """role -> ticket size (or `bug`) -> level."""
    table = {role: {"small": "low", "medium": DEFAULT, "large": DEFAULT} for role in ROLES}
    table["tester"] = dict.fromkeys(SIZES, "low")
    table["resolver"] = dict.fromkeys(SIZES, DEFAULT)  # a conflict is not easier because the ticket is small
    table["architect"] = dict.fromkeys(SIZES, DEFAULT)  # it judges the whole code, whatever the ticket's size
    for role in BUG_ROLES:  # planning large ideas and finding root causes
        table[role].update({"large": "high", BUG: "high"})
    return table


def build(data: object) -> dict[str, dict[str, str]]:
    """The default table with the `models.effort` block of a config file on top. Raises ValueError on bad input."""
    if data is not None and not isinstance(data, dict):
        raise ValueError("models.effort must map roles to {small, medium, large} levels")
    table = default_table()
    for role, row in (data or {}).items():
        if role not in table:
            raise ValueError(f"models.effort.{role}: unknown role (use {', '.join(ROLES)})")
        if row is not None and not isinstance(row, dict):
            raise ValueError(f"models.effort.{role} must map ticket sizes to levels, e.g. {{small: low}}")
        for size, level in (row or {}).items():
            if size not in table[role]:
                raise ValueError(f"models.effort.{role}.{size}: use {', '.join(table[role])}")
            if level not in LEVELS:
                raise ValueError(f"models.effort.{role}.{size}: use {', '.join(LEVELS)}")
            table[role][size] = level
    return table


def row_key(role: str, complexity: str, bug: bool) -> str:
    """The key under models.effort.<role> that applies to a ticket."""
    return BUG if bug and role in BUG_ROLES else complexity


def pick(table: dict[str, dict[str, str]], role: str, complexity: str, *, bug: bool = False,
         sensitive: bool = False, escalated: bool = False) -> str:
    """The level of a run. Sensitive tickets and escalated runs never think less than the default."""
    level = table.get(role, {}).get(row_key(role, complexity, bug), DEFAULT)
    return DEFAULT if level in LOWER and (sensitive or escalated) else level


def flag(level: str | None) -> str:
    """The value for `--effort`; "" = pass nothing."""
    return "" if level in (None, DEFAULT) else level
