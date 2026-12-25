"""What each ticket does or waits for, as one symbol and one short word, for `koi status` and `koi ls` (T-487).

The words come from `koi.glance`. The long sentences stay in `koi ls --json` (`commands.tickets._queue_notes`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from koi import activities, gates, glance, queue_places
from koi.textfmt import clip

WIDE = 100  # from this many columns on, the tables of docs/glance.md have their wide layout
_STAGE = {"in_progress": "building", "ready_to_merge": "merge", "needs_human": "-", "paused": "-", "done": "-", "dropped": "-"}
_NOW_CODES = ("merge_check", "check_running")  # wait codes of work that runs right now
_NOW_STAGES = {"landing": "merging", "merging": "merging", "checking": "checking", "merge_check": "verifying"}


@dataclass(frozen=True)
class Note:
    symbol: str  # a key of `glance.SYMBOLS`
    word: str
    who: str = ""  # the role or the work that runs
    rank: int = 0  # place in the queue; 0 = none
    work: Any = None  # the snapshot row of work without AI

    def text(self, unicode: bool, wide: bool = False) -> str:
        if wide and self.work:
            return f"{glance.symbol(self.symbol, unicode)} {activities.label_for(self.work, unicode)}"
        who = f" {self.who}" if wide and self.who else ""
        return f"{glance.symbol(self.symbol, unicode)} {self.word}{who}"


def stage(status: str) -> str:
    """The stage column; `-` where the note says it all (needs you, paused, done, dropped)."""
    return _STAGE.get(status, status.replace("_", " "))


def _wait(code: str, reason=None) -> Note:
    word = glance.word(code, reason)
    if code in _NOW_CODES:
        return Note("now", word)
    return Note("you" if word.startswith("you") else "failed" if word.endswith("failed") else "waits", word)


def _short(doing: str) -> str:
    """The words of work without AI for a narrow terminal, where the title needs the room."""
    return clip(doing.split(" (")[0], 22)


def _of_place(p: queue_places.Place) -> Note:
    if p.kind == "running" and p.work:
        return Note("now", _short(p.work.get("doing") or activities.doing(p.role)), work=p.work)
    if p.kind == "running":
        return Note("now", "running", p.role.replace("_", " "))
    if p.kind == "next":
        return Note("waits", f"next {p.rank or '-'}", rank=p.rank if isinstance(p.rank, int) else 0)
    if p.kind == "waiting":
        return _wait(p.code, p.reason)
    now = _NOW_STAGES.get(p.stage)
    return Note("now", now) if now else _wait("merge_lane")


def of(snap: dict | None, tickets, alive: bool = True) -> dict[str, Note]:
    """Ticket id -> `Note`, from the saved queue snapshot, the one source for what runs. A stopped koi (`alive`
    False) runs nothing, whatever its last snapshot says."""
    notes = {i: _of_place(p) for i, p in queue_places.places(snap).items()}
    if not alive:
        notes = {i: Note("off", "stopped") if n.symbol == "now" else n for i, n in notes.items()}
    for t in tickets:
        if notes.get(t.id, Note("", "")).symbol == "now":
            continue
        if t.status == "done":
            notes[t.id] = Note("ok", "done")
        elif t.status == "dropped":
            notes[t.id] = Note("off", "dropped")
        elif t.status == "paused":
            notes[t.id] = Note("off", "paused")
        elif gates.open_gate(t):
            notes[t.id] = _wait("approval")
        elif t.status == "needs_human":
            notes[t.id] = Note("you", "you")
    return notes
