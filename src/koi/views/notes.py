"""What each ticket does or waits for, as one symbol and one short word, for `koi status` and `koi ls` (T-487).

The words come from `koi.glance`. The long sentences stay in `koi ls --json` (`commands.tickets._queue_notes`)."""
from __future__ import annotations

from dataclasses import dataclass

from koi import gates, glance, queue

WIDE = 100  # from this many columns on, the tables of docs/glance.md have their wide layout
_STAGE = {"in_progress": "building", "ready_to_merge": "merge", "needs_human": "-", "paused": "-", "done": "-"}
_NOW_CODES = ("merge_check", "check_running")  # wait codes of work that runs right now
_NOW_STAGES = {"landing": "merging", "merging": "merging", "checking": "checking", "merge_check": "verifying"}


@dataclass(frozen=True)
class Note:
    symbol: str  # a key of `glance.SYMBOLS`
    word: str
    who: str = ""  # the role or the work that runs
    rank: int = 0  # place in the queue; 0 = none

    def text(self, unicode: bool, wide: bool = False) -> str:
        who = f" {self.who}" if wide and self.who else ""
        return f"{glance.symbol(self.symbol, unicode)} {self.word}{who}"


def stage(status: str) -> str:
    """The stage column; `-` where the note says it all (needs you, paused, done)."""
    return _STAGE.get(status, status.replace("_", " "))


def _wait(code: str, reason=None) -> Note:
    word = glance.word(code, reason)
    if code in _NOW_CODES:
        return Note("now", word)
    return Note("you" if word.startswith("you") else "failed" if word.endswith("failed") else "wait", word)


def _of_snapshot(snap: dict | None) -> dict[str, Note]:
    g, notes = queue._g, {}
    for r in g(snap, "running", []) or []:
        if g(r, "ticket", g(r, "id")):
            notes.setdefault(str(g(r, "id")), Note("now", "running", str(g(r, "role") or "").replace("_", " ")))
    for e in g(snap, "next", []) or []:
        rank = g(e, "rank")
        notes.setdefault(str(g(e, "id")), Note("wait", f"next {rank or '-'}", rank=rank if isinstance(rank, int) else 0))
    for grp in g(snap, "waiting", []) or []:
        code = str(g(grp, "code", ""))
        for e in g(grp, "entries", []) or []:
            reason = next((r for r in g(e, "reasons", []) or [] if g(r, "code") == code), None)
            notes.setdefault(str(g(e, "id")), _wait(code, reason))
    for e in g(snap, "merge_queue", []) or []:  # a ticket of the merge line without a reason of its own
        now = _NOW_STAGES.get(str(g(e, "stage")))
        notes.setdefault(str(g(e, "id")), Note("now", now) if now else _wait("merge_lane"))
    return notes


def of(snap: dict | None, tickets, runs=(), alive: bool = True) -> dict[str, Note]:
    """Ticket id -> `Note`, from the saved queue snapshot. `runs`: the active runs of the store. A stopped koi
    (`alive` False) runs nothing, whatever its last snapshot says."""
    notes = _of_snapshot(snap)
    for r in runs:
        if r["role"] != "command":  # a command stage: the snapshot names it by its stage
            notes[r["ticket_id"]] = Note("now", "running", r["role"])
    if not alive:
        notes = {i: Note("stop", "stopped") if n.symbol == "now" else n for i, n in notes.items()}
    for t in tickets:
        if notes.get(t.id, Note("", "")).symbol == "now":
            continue
        if t.status == "done":
            notes[t.id] = Note("ok", "done")
        elif t.status == "paused":
            notes[t.id] = Note("stop", "paused")
        elif gates.open_gate(t):
            notes[t.id] = _wait("approval")
        elif t.status == "needs_human":
            notes[t.id] = Note("you", "you")
    return notes
