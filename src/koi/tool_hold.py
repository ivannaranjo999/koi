"""A usage limit hit by a run of a tool that is not claude holds that tool only (T-432): `store["tool_hold:<tool>"]` is
the time its runs may start again. `budget.tool_gate` reads it; the project and its Claude runs go on."""

from __future__ import annotations

import datetime as dt

HOLD = dt.timedelta(minutes=30)  # these tools do not say when their limit resets


def hold(store, tool: str, now: dt.datetime | None = None) -> dt.datetime:
    until = (now or dt.datetime.now(dt.timezone.utc)) + HOLD
    store.set(f"tool_hold:{tool}", until.isoformat())
    return until


def held_until(store, tool: str, now: dt.datetime) -> dt.datetime | None:
    """When the tool's runs may start again, or None when nothing holds it."""
    try:
        until = dt.datetime.fromisoformat(store.get(f"tool_hold:{tool}") or "")
    except ValueError:
        return None
    return until if until > now else None


def clear(store) -> None:
    """End every wait of a tool: after its usage limit and after an outage of its service (`koi resume --force`)."""
    from koi import executors, outage
    for tool in executors.names():
        store.set(f"tool_hold:{tool}", None)
        outage.clear(store, tool)
