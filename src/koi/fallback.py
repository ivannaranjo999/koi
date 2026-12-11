"""Fallback tool eligibility: a pure decision, no I/O. The engine does not call it yet (T-176)."""
from __future__ import annotations

from typing import Any

from koi.config import TIERS


def choose(cfg: Any, stage: Any, ticket_meta: dict, primary_tool: str, gate_closed: bool) -> str | None:
    """Return the fallback tool for this stage, or None when the primary tool must be used/waited for.

    Needs: `cfg.fallback_tool` set and different from the primary, the stage listed in `cfg.fallback_stages`,
    a ticket that is not `risk: sensitive` (never configurable), complexity within `cfg.fallback_max_complexity`,
    and a closed gate. `command` stages (no AI) never fall back. `stage` is a Stage or a stage id.
    """
    tool = getattr(cfg, "fallback_tool", "") or ""
    if not tool or tool == primary_tool or not gate_closed:
        return None
    stage_id = getattr(stage, "id", stage)
    if getattr(stage, "tool", None) == "command" or getattr(stage, "command", None):
        return None
    if stage_id not in (getattr(cfg, "fallback_stages", None) or []):
        return None
    meta = ticket_meta or {}
    if meta.get("risk") == "sensitive":
        return None
    cap = getattr(cfg, "fallback_max_complexity", "small")
    default = getattr(getattr(cfg, "models", None), "default_complexity", "medium")
    complexity = str(meta.get("complexity") or default)
    if complexity not in TIERS or cap not in TIERS or TIERS.index(complexity) > TIERS.index(cap):
        return None
    return tool
