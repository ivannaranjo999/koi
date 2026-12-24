"""Where the saved queue snapshot puts each ticket: the one reading of it for `koi status` and `koi ls` (T-487).

The snapshot is also the one source for what runs (`koi.activities`). `views.notes` turns a place into a short word,
`commands.tickets._queue_notes` into the sentence of `koi ls --json`. Pure."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from koi import activities
from koi.queue import _g


@dataclass(frozen=True)
class Place:
    kind: str  # running | next | waiting | line (in the merge line, without a reason of its own)
    role: str = ""  # running: the role or the work
    model: str = ""  # running
    rank: Any = None  # next: the place in the queue
    code: str = ""  # waiting: the wait code
    reason: Any = None  # waiting: the reason with that code
    stage: str = ""  # line: what the merge line does with it


def places(snap: dict | None) -> dict[str, Place]:
    """Ticket id -> its place. The first that fits counts: running, next, waiting, merge line."""
    out: dict[str, Place] = {}
    for r in _g(snap, "running", []) or []:
        if _g(r, "ticket", _g(r, "id")):  # agents come first; `other_work` has the work without a ticket
            out.setdefault(str(_g(r, "id")), Place("running", role=str(_g(r, "role") or ""),
                                                   model=str(_g(r, "model") or "")))
    for e in _g(snap, "next", []) or []:
        out.setdefault(str(_g(e, "id")), Place("next", rank=_g(e, "rank", "-")))
    for grp in _g(snap, "waiting", []) or []:
        code = str(_g(grp, "code", ""))
        for e in _g(grp, "entries", []) or []:
            reason = next((r for r in _g(e, "reasons", []) or [] if _g(r, "code") == code), None)
            out.setdefault(str(_g(e, "id")), Place("waiting", code=code, reason=reason))
    for e in _g(snap, "merge_queue", []) or []:
        out.setdefault(str(_g(e, "id")), Place("line", stage=str(_g(e, "stage") or "")))
    return out


def other_work(snap: dict | None) -> list[str]:
    """The names of the running work that belongs to no ticket, e.g. a deploy."""
    return [str(_g(r, "id") or "") for r in _g(snap, "running", []) or [] if not _g(r, "ticket", _g(r, "id"))]


def _running(snaps) -> list[dict]:
    return [r for snap in snaps for r in _g(snap, "running", []) or []]


def agents(snaps) -> int:
    """How many AI agents run, over the snapshots of several projects."""
    return activities.agents(_running(snaps))


def work_text(snaps) -> str:
    """The work without AI that runs beside them: `1 check, 2 merges`."""
    return activities.work_text(activities.work(_running(snaps)))
