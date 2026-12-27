"""`koi doctor`, the Gates place: the approve stages and what they apply to (no AI)."""
from __future__ import annotations

from koi import places


def check_gates(cfg) -> list:
    """[] without an approve stage, else one line about all of them."""
    from koi.doctor import Check

    lines = places.gate_lines(cfg.workflow)
    return [Check("gates", True, "; ".join(lines))] if lines else []
