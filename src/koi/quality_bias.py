"""`models.quality_bias`: how much success weighs against cost where code is written and reviewed. Pure functions.

`cost` leaves the cheap default routing (the medium tier for every build) and learning alone, `balanced` lifts large
tickets to the strongest tier, `quality` medium ones too. Learning never picks a lower tier for lifted work; the one
exception is a small share of first medium builds that try the medium tier (`ModelsMixin._first_normal_build`). Small
tickets and every other role always keep the cheap routing. The cost of the choice is estimated in quality_cost.py."""

from __future__ import annotations

BIASES = ("cost", "balanced", "quality")
DEFAULT = "quality"
LIFTED_ROLES = ("builder", "reviewer")
STRONGEST = "large"
_SIZES = {"cost": (), "balanced": ("large",), "quality": ("medium", "large")}


def lifted(bias: str, role: str, complexity: str) -> bool:
    """True when `bias` wants the strongest tier for this role and ticket size."""
    return role in LIFTED_ROLES and complexity in _SIZES[bias]


def apply_routing(routing: dict[str, dict[str, str]], bias: str) -> dict[str, dict[str, str]]:
    """A copy of `routing` with the cells `bias` lifts set to the strongest tier."""
    out = {role: dict(table) for role, table in routing.items()}
    for role in LIFTED_ROLES:
        for size in _SIZES[bias]:
            out.setdefault(role, {})[size] = STRONGEST
    return out
