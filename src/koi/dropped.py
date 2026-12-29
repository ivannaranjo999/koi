"""Rules about dropped tickets ("we will not do this", T-201). Pure: no board writes, no engine import.

`dropped` is an end like `done`, but nothing was built: left out of lists by default, in no release note and no cost average. What a
person does with it is in `koi.drop_ops`; the coordinator puts its branch away (`engine_parts/drops.py`)."""

from __future__ import annotations

from typing import Mapping

from koi.board import CLOSED, Ticket, normalize_id

DROPPED = "dropped"
REASON = "dropped_reason"  # front matter: why it will not be done
TAG = "dropped_tag"  # front matter: the git tag that keeps the work of its deleted branch
ALL_PARTS = "all its parts were dropped"  # the reason koi gives a split parent
_NOT_FLAGGED = (*CLOSED, "paused", "split")  # nothing waits: closed, set aside, or its parts carry the work


def blockers(t: Ticket, status_of: Mapping[str, str]) -> list[str]:
    """The dropped tickets an open ticket waits for: without a person it would wait forever."""
    if t.status in _NOT_FLAGGED:
        return []
    ids = dict.fromkeys(normalize_id(i) for i in [*t.depends_on, *t.ships_with])
    return [i for i in ids if status_of.get(i) == DROPPED]


def depends_text(ids: list[str]) -> str:
    """What the queue and Needs you say about such a ticket."""
    return "depends on dropped " + ", ".join(ids)


def one_line(text) -> str:
    return " ".join(str(text or "").split())


def reason(t: Ticket) -> str:
    """Why a person dropped it, on one line; "" when the ticket does not say."""
    return one_line(t.meta.get(REASON))


def undrop_command(tid: str) -> str:
    """The command that puts a dropped ticket back."""
    return f"koi set {tid} status=backlog"


class StillDropped(ValueError):
    """A command would move a dropped ticket on; only putting it back does that (`undrop_command`)."""


def leave_refusal(t: Ticket) -> str:
    """Why this ticket cannot get another status now; "" when it can."""
    return f"{t.id} is dropped: put it back first with `{undrop_command(t.id)}`" if t.status == DROPPED else ""


def movable(t: Ticket) -> Ticket:
    """`t` itself, for commands that change its status; raises StillDropped for a dropped one."""
    if why := leave_refusal(t):
        raise StillDropped(why)
    return t


def sentence(t: Ticket) -> str:
    """Why koi does nothing with a dropped ticket."""
    why = reason(t)
    return f"It was dropped: {why.rstrip('.')}." if why else "It was dropped: koi does not work on it."


def open_parts(t: Ticket, tickets: list[Ticket]) -> list[Ticket]:
    """The parts of a split ticket, and theirs, that are neither done nor dropped, by number."""
    found, todo = {t.id: t}, [t.id]
    while todo:
        pid = todo.pop()
        for c in tickets:
            if c.id not in found and normalize_id(str(c.meta.get("parent") or "")) == pid:
                found[c.id] = c
                todo.append(c.id)
    return sorted((c for c in found.values() if c is not t and c.status not in CLOSED), key=lambda c: c.number)


def refusal(t: Ticket) -> str:
    """Why this ticket cannot be dropped; "" when it can."""
    if t.status == DROPPED:
        return f"{t.id} is dropped already"
    if t.status == "done" or (t.status == "needs_human" and t.meta.get("return_to") == "done"):
        return f"{t.id} is built and merged: it cannot be dropped"
    return ""
