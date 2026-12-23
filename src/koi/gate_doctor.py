"""`koi doctor`, the Gates place: the approve stages and what they apply to (no AI)."""
from __future__ import annotations

from koi import places


def check_gates(cfg) -> list:
    """[] without an approve stage; a warning when a `when: design` gate cannot see screenshots."""
    from koi.doctor import Check

    lines = places.gate_lines(cfg.workflow)
    if not lines:
        return []
    what = "; ".join(lines)
    if cfg.proof.mode == "off" and any(s.kind == "approve" and s.when == "design" for s in cfg.workflow.stages):
        return [Check("gates", False, f"{what}; proof.mode is off, so there are no screenshots to tell design work by",
                      "koi config set proof.mode require (or warn), or use `when: all`", required=False)]
    return [Check("gates", True, what)]
