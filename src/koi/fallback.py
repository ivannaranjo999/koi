"""Fallback tool eligibility: a pure decision, no I/O. The engine does not call it yet."""
from __future__ import annotations

from typing import Any

from koi import fixed_values
from koi.config_models import TIERS


def choose(cfg: Any, stage: Any, ticket_meta: dict, primary_tool: str, gate_closed: bool) -> str | None:
    """Return the fallback tool for this stage, or None when the primary tool must be used/waited for.

    Needs: `cfg.fallback_tool` set and different from the primary, a ticket that is not `risk: sensitive`
    (never configurable) and at most `fixed_values.FALLBACK_MAX_COMPLEXITY`, and a closed gate. Every agent stage may
    fall back, `command` stages (no AI) never do. `stage` is a Stage or a stage id.
    """
    tool = getattr(cfg, "fallback_tool", "") or ""
    if not tool or tool == primary_tool or not gate_closed:
        return None
    if getattr(stage, "tool", None) == "command" or getattr(stage, "command", None):
        return None
    meta = ticket_meta or {}
    if meta.get("risk") == "sensitive":
        return None
    complexity = str(meta.get("complexity") or fixed_values.DEFAULT_COMPLEXITY)
    if complexity not in TIERS or TIERS.index(complexity) > TIERS.index(fixed_values.FALLBACK_MAX_COMPLEXITY):
        return None
    return tool
