"""The one queue of waiting full checks and ready merges: its order and its display. Pure: no git, Board or Store."""

from __future__ import annotations


def sort_key(ticket, hotfix: bool = False) -> tuple[int, int, int]:
    """Bugs and hotfixes first, then priority (1 before 5), then the ticket number."""
    number = ticket.id.rsplit("-", 1)[-1]
    return (0 if hotfix or ticket.kind == "bug" else 1, ticket.priority, int(number) if number.isdigit() else 0)


def merge_rank(ticket, hotfix: bool = False, conflicted: bool = False, budget_spent: bool = False) -> tuple:
    """Order of ready merges: resolver budget spent, then bugs and hotfixes, then clean before conflicted ones."""
    key = sort_key(ticket, hotfix)
    if budget_spent:
        return -1, key  # lands next, without a resolver (T-307)
    return key[0] * 2 + (1 if conflicted else 0), key


# What a ticket in the line does now, first in line first.
STAGES = ("landing", "merging", "checking", "waiting_merge", "waiting_check")


def stage(tid: str, ready: bool, landing: str | None, merging, checking) -> str:
    """The stage of a ticket in the line. `ready`: it is ready_to_merge (else its full check is pending)."""
    if not ready:
        return "checking" if tid in checking else "waiting_check"
    if landing is not None and str(landing) == tid:
        return "landing"
    return "merging" if tid in merging else "waiting_merge"


def blocked_by(data: dict) -> list[str]:
    """The tickets a recorded queue reason waits for, from its `data`."""
    return [str(x) for x in data.get("waits_for") or data.get("checks") or data.get("partners") or []]


def waiting_text(pos: int) -> str:
    return f"waits for the full check, number {pos} in the merge queue"


def build(items: list[dict]) -> list[dict]:
    """The line as JSON-able dicts with `pos` from 1. `items`: {id, title, stage, rank, text, blocked_by}, where
    `rank` orders the tickets of one stage (`merge_rank`)."""
    line = sorted(items, key=lambda i: (STAGES.index(i["stage"]), i["rank"]))
    return [{"pos": n, "id": i["id"], "title": i["title"], "stage": i["stage"], "text": i["text"],
             "blocked_by": list(i["blocked_by"])} for n, i in enumerate(line, 1)]
