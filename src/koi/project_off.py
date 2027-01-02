"""`project.enabled: false` in a running koi: the project starts nothing (`Engine.switched_off_steps`), and once what
was going has ended it is left out, as at a start of koi. Switched on again, it joins like a new one."""

from __future__ import annotations

import sys

from koi import shared_budget


def drop(sup) -> None:
    """Forget every switched-off project of `sup` that has no agent and no merge left."""
    for name, e in list(sup.engines.items()):
        if e.cfg.enabled or not e.nothing_going():
            continue
        del sup.engines[name]
        shared_budget.left(sup, name)
        print(f"[koi] {name}: left out, project.enabled is false", file=sys.stderr, flush=True)
