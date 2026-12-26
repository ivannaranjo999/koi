"""Restart one running agent for a person (T-525): the dashboard asks, the supervisor calls `restart`.

Stopping one is no action of its own: it is pausing its ticket (`ops.pause`, `koi.person_stop`)."""

from __future__ import annotations


def restart(engine, run_id: int) -> str:
    """End the run and leave its ticket in its stage, so the scheduler starts the stage again: the work is kept, no
    attempt is counted. The request may be old: ValueError when this run is not the one that works now."""
    store = engine.store
    run = store.run(run_id)
    if run is None:
        raise ValueError(f"no such run: {run_id}")
    tid, name = run["ticket_id"], f"{run['role']} run {run_id}"
    if run["status"] != "running" or store.runs(tid, limit=1)[0]["id"] != run_id:
        raise ValueError(f"{tid}: {name} has already ended; nothing was restarted")
    if not run["handle"]:
        raise ValueError(f"{tid}: {name} is still starting, try again")
    if why := engine._person_stop(tid):
        raise ValueError(f"{tid}: {name} is not restarted: {why}")
    if not engine.stop_unless_ended(run):
        return f"{tid}: {name} had just ended by itself; its result counts and nothing was restarted"
    if store.run(run_id)["status"] != "interrupted":  # saving its work failed, and the ticket says why
        raise ValueError(f"{tid}: {name} was stopped, but koi could not save its work; see `koi show {tid}`")
    if run["role"] == "resolver":
        engine.uncount_resolver(run)  # a person's restart does not use up limits.max_resolver_runs
    store.event("run_restarted", f"{name}: a person stopped it so that it starts again", tid)
    return f"{tid}: {name} stopped, its work is kept. {_next(engine, run['role'])}"


def _next(engine, role: str) -> str:
    what = "The merge starts again" if role == "resolver" else f"The {role} starts again"
    if engine.store.get("paused") == "1":
        return f"{what} after Resume: {engine.cfg.name} is paused."
    if engine.usage_paused():
        return f"{what} when the usage pause ends."
    return f"{what} when a slot is free."
