"""When a person closes, pauses or moves away a ticket, its work must stop (T-469). Pure rules, no engine import.

A status set by a person (`ops.set_status`: CLI, dashboard, Telegram, kAI) leaves `human_status` in the ticket. Any
other status change drops it (`Board.update`), so a status koi set itself never stops a run. The coordinator does the
stopping (`engine_parts/person_stops.py`), because only it reaches the runners."""

from __future__ import annotations

from koi import queue as queue_mod
from koi.board import HUMAN_STATUS, Ticket
from koi.workflow import END, Workflow

_WORDS = {"done": "closed", "paused": "paused", "dropped": "dropped"}


def reason(t: Ticket, wf: Workflow) -> str | None:
    """`the ticket was closed` when a person gave the ticket a status that means "do not work on it now", else None."""
    status = t.status
    if t.meta.get(HUMAN_STATUS) != status or status == "ready_to_merge":  # ready: koi still merges it
        return None
    stage = wf.get(status)
    if stage and stage.id != END and not stage.waits_for_person:
        return None  # an agent, a command or koi itself goes on with it
    return f"the ticket was {_WORDS.get(status) or f'moved to {status}'}"


def notice(cfg, store, board, tid: str, koi_runs: bool) -> str:
    """What to add to the answer of a status change: what the coordinator will stop. "" when there is nothing."""
    t = board.get(tid)
    if not koi_runs or not reason(t, cfg.workflow):
        return ""
    runs = [r for r in store.active_runs() if r["ticket_id"] == t.id]
    if runs:
        what = "agent" if any(r["tool"] != "command" for r in runs) else "command"
    else:
        rows = (queue_mod.load(store) or {}).get("running") or []
        kinds = {r.get("role") for r in rows if isinstance(r, dict) and r.get("ticket") == t.id}
        what = "full check" if "check" in kinds else "merge tests" if "merge" in kinds else ""
    return f". koi will stop its running {what}; the work so far is kept" if what else ""
