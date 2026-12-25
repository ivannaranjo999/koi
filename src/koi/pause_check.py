"""While koi waits for Claude usage: look again, and go on as soon as there is room (e.g. after a usage reset).

Without this a pause lasted until the time computed when it began, whatever happened to the usage since."""

from __future__ import annotations

import json

from koi import push_text

PROBE_EVERY_S = 3600
DROP = 10  # points a window must fall before a pause that a refused run caused ends early: `/usage` lags behind it
ASK = "usage_check"  # store key set by `koi resume --force`: check the real numbers now


def used(gate) -> dict:
    return {w["name"]: w["pct"] for w in reversed(getattr(gate, "windows", None) or [])}  # the all-models week wins


def recheck(sup) -> None:
    """Before scheduling, for the projects on the shared Claude budget."""
    budget = sup.sub_budget
    if not hasattr(budget, "check_now"):  # none, or one that does not read Claude's usage
        return
    engines = [e for e in sup.engines.values() if e.budget is budget]
    asked = [e for e in engines if e.store.get(ASK)]
    for e in asked:
        e.store.set(ASK, None)
    if asked and hasattr(budget, "pace_hold"):
        budget.pace_hold.clear()
    waiting = [e for e in engines if e.usage_paused()]
    if asked or waiting:
        budget.check_now(0 if asked else PROBE_EVERY_S)
    if not waiting:
        return
    gate = budget.gate()
    if gate.allowed == 0 or gate.kind == "usage_unknown":
        return
    ended = [e for e in waiting if _over(e, used(gate))]
    for i, e in enumerate(ended):
        e.store.set("paused_until", None)
        e.store.set("pause_info", None)
        if i == 0:  # one message for the account
            e.notify("Resuming: there is room in your Claude usage again.", kind="resume",
                     short=push_text.running(used(gate)))


def _over(e, now: dict) -> bool:
    try:
        info = json.loads(e.store.get("pause_info") or "{}")
    except ValueError:
        info = {}
    if not info.get("hit"):
        return True
    before = info.get("used") or {}
    return any(before.get(k, 0) - pct >= DROP for k, pct in now.items())
