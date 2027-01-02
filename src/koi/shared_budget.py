"""Which projects wait on the shared Claude subscription budget of a Supervisor: only those that can run claude, and
what that budget is judged by: never the settings of one project, so the order of loading does not matter.

Settings reload while koi runs, so `refresh` checks again before every scheduling round: a project switched to claude
must not keep a budget without the `/usage` gate, and one that left claude must not wait on it. `follow` takes over a
change of `billing.reserve_for_me` or `billing.pace` in koi.yaml (`machine_billing.py`)."""

from __future__ import annotations

import dataclasses

from koi import budget as budget_mod, machine_billing, paths, usage_probe
from koi.config_sections import BillingConfig
from koi.store import Store


class SharedSettings:
    """What the shared budget reads as its config: the billing keys of the whole computer, and as `max_parallel` the
    largest one of the projects on it (each project still keeps to its own)."""

    def __init__(self, billing: BillingConfig):
        self.billing = dataclasses.replace(billing)  # a copy: changing it changes no project


def join(sup, cfg):
    """The budget for a project that joins `sup`: the shared one, or None (the engine makes its own)."""
    if cfg.billing.mode != "subscription" or not budget_mod.uses_claude(cfg):
        return None
    if sup.sub_budget is None:
        kwargs = {"fetch": sup.usage_fetch} if sup.usage_fetch else {"probe": usage_probe.probe}
        sup.sub_budget = budget_mod.SubscriptionBudget(SharedSettings(cfg.billing), Store(paths.global_db()), **kwargs)
    _share_max(sup, cfg)
    return sup.sub_budget


def _share_max(sup, joining=None) -> None:
    shared = getattr(sup.sub_budget, "cfg", None)
    if not isinstance(shared, SharedSettings):
        return  # the budget of a single engine (`Supervisor.solo`) reads that engine's config
    caps = [e.cfg.billing.max_parallel for e in sup.engines.values() if getattr(e, "budget", None) is sup.sub_budget]
    if joining is not None:
        caps.append(joining.billing.max_parallel)
    if caps:
        shared.billing.max_parallel = max(caps)


def follow(sup) -> None:
    """A change of the billing keys in koi.yaml counts at once, in every project and in the shared budget."""
    stamp = machine_billing.stamp()
    if stamp == sup.billing_stamp:
        return
    sup.billing_stamp = stamp
    values = machine_billing.read()
    if values is None:
        return  # koi.yaml cannot be used as it is: keep what counted before
    targets = [e.cfg.billing for e in sup.engines.values()]
    shared = getattr(sup.sub_budget, "cfg", None)
    if isinstance(shared, SharedSettings):
        targets.append(shared.billing)
    for billing in targets:
        for name in machine_billing.NAMES:
            setattr(billing, name, getattr(values, name))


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
            left(sup, e.cfg.name)
    _share_max(sup)  # a project's `max_parallel` may have been reloaded


def left(sup, name: str) -> None:
    """A project left the shared budget: its runs are no longer read; without projects `/usage` is not read."""
    getattr(sup.sub_budget, "_streams", {}).pop(name, None)
    if not any(e.budget is sup.sub_budget for e in sup.engines.values()):
        sup.sub_budget = None
    else:
        _share_max(sup)
