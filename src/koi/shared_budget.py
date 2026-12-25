"""Which projects wait on the shared Claude subscription budget of a Supervisor (T-432): only those that can run claude.

Settings reload while koi runs, so `refresh` checks again before every scheduling round: a project switched to claude
must not keep a budget without the `/usage` gate, and one that left claude must not wait on it."""

from __future__ import annotations

from koi import budget as budget_mod, paths, usage_probe
from koi.store import Store


def join(sup, cfg):
    """The budget for a project that joins `sup`: the shared one, or None (the engine makes its own)."""
    if cfg.billing.mode != "subscription" or not budget_mod.uses_claude(cfg):
        return None
    if sup.sub_budget is None:
        kwargs = {"fetch": sup.usage_fetch} if sup.usage_fetch else {"probe": usage_probe.probe}
        sup.sub_budget = budget_mod.SubscriptionBudget(cfg, Store(paths.global_db()), **kwargs)
    return sup.sub_budget


def refresh(sup) -> None:
    for e in sup.engines.values():
        own = getattr(e, "budget", None)
        if isinstance(own, budget_mod.ToolOnlyBudget):
            shared = join(sup, e.cfg)
            if shared is not None:
                e.set_budget(shared)
            elif e.store.get("paused_until"):  # a Claude pause from before the project left claude
                e.store.set("paused_until", None)
                e.store.set("pause_info", None)
        elif own is not None and own is sup.sub_budget and not budget_mod.uses_claude(e.cfg):
            e.set_budget(budget_mod.ToolOnlyBudget(e.cfg, e.store))
            e.store.set("paused_until", None)
            e.store.set("pause_info", None)
            left(sup, e.cfg.name, e.cfg)


def left(sup, name: str, cfg) -> None:
    """A project left the shared budget: it no longer lends it its settings; without projects `/usage` is not read."""
    getattr(sup.sub_budget, "_streams", {}).pop(name, None)
    rest = [e for e in sup.engines.values() if e.budget is sup.sub_budget]
    if not rest:
        sup.sub_budget = None
    elif getattr(sup.sub_budget, "cfg", None) is cfg:
        sup.sub_budget.cfg = rest[0].cfg
