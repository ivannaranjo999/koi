"""Fallback tool eligibility: a pure decision, no I/O."""
from __future__ import annotations

from typing import Any

from koi import fixed_values
from koi.config_models import TIERS
from koi.workflow import Stage


def stage_may(stage: Stage) -> bool:
    """Whether runs of this stage may use the fallback tool: every stage that runs an AI, never a `command` stage."""
    return stage.picked_up and stage.tool != "command" and not stage.command


def choose(cfg: Any, stage: Stage, ticket_meta: dict, primary_tool: str, gate_closed: bool) -> str | None:
    """Return the fallback tool for this stage, or None when the primary tool must be used/waited for.

    Needs: `cfg.fallback_tool` set and different from the primary, a ticket that is not `risk: sensitive`
    (never configurable) and at most `fixed_values.FALLBACK_MAX_COMPLEXITY`, and a closed gate. Which stages
    may: `stage_may`.
    """
    tool = getattr(cfg, "fallback_tool", "") or ""
    if not tool or tool == primary_tool or not gate_closed:
        return None
    if not stage_may(stage):
        return None
    meta = ticket_meta or {}
    if meta.get("risk") == "sensitive":
        return None
    complexity = str(meta.get("complexity") or fixed_values.DEFAULT_COMPLEXITY)
    if complexity not in TIERS or TIERS.index(complexity) > TIERS.index(fixed_values.FALLBACK_MAX_COMPLEXITY):
        return None
    return tool
