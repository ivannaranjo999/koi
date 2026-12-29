"""Where the saved queue snapshot puts each ticket: the one reading of it for `koi status` and `koi get tickets` (T-487).

The snapshot is also the one source for what runs (`koi.activities`). `views.notes` turns a place into a short word,
`commands.get_cmd._queue_notes` into the sentence of `koi get tickets -o json`. Pure."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from koi import activities, glance
from koi.queue import _g, global_reason


@dataclass(frozen=True)
class Place:
    kind: str  # running | next | waiting | line (in the merge line, without a reason of its own)
    role: str = ""  # running: the role or the work
    model: str = ""  # running
    activity: str = ""  # running: the key of its activity, `run:7` for an agent run
    work: Any = None  # running without AI: its row, for `activities.label`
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
                                                   model=str(_g(r, "model") or ""),
                                                   activity=str(_g(r, "activity") or ""),
                                                   work=None if activities.is_ai(r) else r))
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


def waits(snap: dict | None) -> dict[str, dict]:
    """Ticket id -> {label, why} of every ticket that waits: the tag of its board card and the whole reason. A ticket
    that is next waits for the limit that holds or slows everyone, else for a free slot."""
    limit = _g(_g(snap, "now"), "limit")
    everyone = global_reason(snap) or (limit if _g(limit, "code") == "usage_slow" else None)
    out = {}
    for tid, p in places(snap).items():
        if p.kind == "waiting":
            code, reason = p.code, p.reason
        elif p.kind == "next":
            code, reason = (str(_g(everyone, "code")), everyone) if everyone else ("no_slot", None)
        elif p.kind == "line":
            code, reason = "merge_lane", None
        else:
            continue
        out[tid] = {"label": glance.wait_label(code, reason), "why": str(_g(reason, "text") or "")}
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
