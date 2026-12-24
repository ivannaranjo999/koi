"""The share of each Claude usage window that is kept for the person (`billing.reserve_for_me`), also from running agents.

The gate only decides about new agents. One that already runs could go on until the whole window is used up, and with
it the person's own Claude. So at the line koi stops the agents; their work is saved and goes on after the reset."""

from __future__ import annotations

import datetime as dt

from koi import push_text, times

CONFIRM_EVERY_S = 60


def claude_runs(engines) -> list[tuple]:
    """(engine, run) of the agents that use Claude: not commands, and not other AI tools, which have their own limits."""
    return [(e, r) for e in engines for r in e.store.active_runs()
            if r["tool"] != "command" and not e._tool_unmetered(r["tool"])]


def _reached(budget, line: float) -> list[tuple[str, object]]:
    """The session and the all-models week at the line: the two windows that real requests confirm (`/usage` can be old)."""
    u = budget.usage()
    if u is None:
        return []
    named = [("session", u.session), ("week", u.weeks[0] if u.weeks else None)]
    return [(name, w) for name, w in named if w is not None and w.pct >= line]


def protect(sup) -> None:
    budget = sup.sub_budget
    if not hasattr(budget, "check_now"):  # none, or one that does not read Claude's usage
        return
    engines = [e for e in sup.engines.values() if e.budget is budget]
    runs = claude_runs(engines)
    line = (1 - budget.cfg.billing.reserve_for_me) * 100
    if not runs or not _reached(budget, line):
        return
    budget.check_now(CONFIRM_EVERY_S)  # stopping costs work: be sure
    over = _reached(budget, line)
    if not over:
        return
    for e, r in runs:
        sup._guard(e, lambda e=e, r=r: (e.runner.stop(r["handle"]), e.finish_run(r, interrupted=True)), "stopping agents")
    now = dt.datetime.now(dt.timezone.utc)
    resets = [w.resets for _, w in over if w.resets and w.resets > now]
    until = max(resets) if resets else now + dt.timedelta(minutes=30)
    said = " and ".join(f"{name} {w.pct:.0f}% used" for name, w in over)
    n = len(runs)
    runs[0][0].notify(
        f"Stopped {n} agent{'s' if n != 1 else ''}: {said}, the rest is kept for you (billing.reserve_for_me). "
        f"Their work is saved and goes on around {times.token(until)}.", kind="usage_stop",
        short=push_text.stopped_agents(n, [(name, w.pct) for name, w in over], until))
    waiting = [e for e in engines if not e.usage_paused()]
    if waiting:
        gate = budget.gate()
        gate.resume_at = max(until, gate.resume_at) if gate.resume_at else until
        sup._pause_subscription(waiting, gate)
