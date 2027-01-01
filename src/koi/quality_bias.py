"""`models.quality_bias`: how much success weighs against cost where code is written and reviewed. Pure functions.

`cost` leaves the cheap default routing (the medium tier for every build) and learning alone. `balanced` (the default)
lifts large tickets and the builder's sensitive medium ones to the strongest tier, `quality` every medium and large one.
Learning never picks a lower tier for lifted work; the one exception is a small share of first medium builds that try
the medium tier (`ModelsMixin._first_normal_build`). Small tickets and every other role always keep the cheap routing.
This module alone says what a bias lifts; `ModelsConfig.start_tier` puts it on the built-in table. The cost of the choice is
estimated in quality_cost.py."""

from __future__ import annotations

BIASES = ("cost", "balanced", "quality")
DEFAULT = "balanced"
LIFTED_ROLES = ("builder", "reviewer")
STRONGEST = "large"
SENSITIVE = "sensitive"
_SIZES = {"cost": (), "balanced": ("large",), "quality": ("medium", "large")}
_SENSITIVE_TOO = {"balanced": (("builder", "medium"),)}  # (role, size) lifted only when the ticket is sensitive


def lifted(bias: str, role: str, complexity: str, risk: str = "normal") -> bool:
    """True when `bias` wants the strongest tier for this role, ticket size and risk."""
    return (role in LIFTED_ROLES and complexity in _SIZES[bias]
            or risk == SENSITIVE and (role, complexity) in _SENSITIVE_TOO.get(bias, ()))
