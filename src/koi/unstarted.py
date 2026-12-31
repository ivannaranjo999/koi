"""Why a ticket that could start did not: run by the Supervisor after each scheduling round, when it is
known which runs really started."""

from __future__ import annotations

from koi import limit_reasons, speed, yours_first


def explain(sup) -> None:
    """Queue contract: every candidate of `sup` that did not start gets the reason that really held it."""
    total = sup.gcfg.max_agents_total
    used = sum(len(e.store.active_runs()) for e in sup.engines.values())
    for e in sup.engines.values():  # the pause may have begun after candidates() ran this tick
        if e.usage_paused() and e.store.get("paused") != "1":
            e._hold("usage_gate", e._usage_gate_text(), clears_when=e._usage_gate_when())
        _recheck_role_limits(e)
    for e, t in sup._cands:
        _explain_ticket(sup, e, t, used, total)
    for e in sup.engines.values():
        for t in getattr(e, "_role_recheck", ()):
            _explain_ticket(sup, e, t, used, total)
        e._role_recheck = []


def _recheck_role_limits(e) -> None:
    """`candidates()` counts this tick's own candidates against the role limit. When those did not start, the role has
    room, so the tickets behind them wait for the same thing as the candidates, not for the role limit."""
    e._role_recheck = []
    running: dict[str, int] = {}
    for r in e.store.active_runs():
        running[r["role"]] = running.get(r["role"], 0) + 1
    for r in e.reasons.all():
        if r.code == "role_limit" and running.get(r.data["role"], 0) < r.data["limit"]:
            e.reasons.remove(r)
            e._role_recheck += [e.board.get(tid) for tid in r.tickets]


def _explain_ticket(sup, e, t, used: int, total: int | None) -> None:
    active = e.store.active_runs()
    if t.id in e.started_tick or any(r["ticket_id"] == t.id for r in active) or e.reasons.for_ticket(t.id):
        return
    now = e.board.get(t.id)
    if now.status not in e.active:  # its start failed and koi moved it, e.g. to needs_human
        e._hold(f"status:{now.status}", f"is {now.status.replace('_', ' ')}: koi does not start it", t.id)
        return
    role = e.role_for(t)
    if yours_first.holds(sup, e, t, role):
        e._hold("yours_first", tid=t.id, **limit_reasons.reason("yours_first"))
        return
    own_caps = e.is_unmetered_by_claude(t, role)  # codex etc.: the project's usage gate is not what it waits for
    if e.usage_paused() and not own_caps and not e.is_command_role(role):
        e._hold("usage_gate", e._usage_gate_text(), t.id, clears_when=e._usage_gate_when())
        return
    if sup._reserved.get(e.cfg.name):
        e._hold("resolver_reserved", "the free slot is kept for the conflict resolver", t.id,
                clears_when="when the conflict resolver has started")
        return
    if total is not None and used >= total:
        e._hold("agents_total", tid=t.id, **limit_reasons.reason("agents_total", used, total))
        return
    own_max = e.cfg.billing.max_parallel
    if len(active) >= own_max:
        e._hold("no_slot", tid=t.id, **limit_reasons.reason("no_slot", len(active), own_max))
        return
    scope = sup._gates.get(e.cfg.name)  # the budget that covers this project: (gate, its max_parallel, shared)
    if scope and not own_caps:
        gate, cap, shared = scope
        n = sup.running_total() if shared else len(active)
        if gate.allowed < cap and n >= gate.allowed:
            facts = speed.gate_info_of(gate, cap, n)
            text = speed.gate_text(facts, raw=True)
            e._hold("usage_slow", text or f"the budget allows {gate.allowed} of {cap} agents now", t.id,
                    clears_when="when an agent finishes or the budget allows more",
                    data={"headline": speed.speed_info(facts, raw=True)["text"]} if text else None)
            return
        if n >= cap:  # projects on one subscription share its max_parallel
            e._hold("no_slot", tid=t.id, **limit_reasons.reason("no_slot", n, cap))
            return
    e._hold("start_retry", "its start did not work; koi tries again next tick", t.id,
            clears_when="at the next attempt")
