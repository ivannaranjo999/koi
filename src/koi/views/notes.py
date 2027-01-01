"""What each ticket does or waits for, as one symbol and one short word, for `koi status` and `koi get tickets`.

The words come from `koi.glance`. The long sentences stay in `koi get tickets -o json` (`commands.get_cmd._queue_notes`)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from koi import activities, gates, glance, needs, queue_places, run_warnings, sent_back, times
from koi.textfmt import clip

WIDE = 100  # from this many columns on, the tables of docs/glance.md have their wide layout
_STAGE = {"in_progress": "building", "ready_to_merge": "merge", "needs_human": "-", "paused": "-", "done": "-", "dropped": "-"}
_NOW_CODES = ("merge_check",)  # wait codes of work that runs right now
_NOW_STAGES = {"landing": "merging", "merging": "merging", "merge_check": "verifying"}


@dataclass(frozen=True)
class Note:
    symbol: str  # a key of `glance.SYMBOLS`
    word: str
    who: str = ""  # the role or the work that runs
    rank: int = 0  # place in the queue; 0 = none
    work: Any = None  # the snapshot row of work without AI
    warn: str = ""  # the short word of what may be wrong with the running agent
    long: str = ""  # the word of a wide terminal, when there is more to say

    def text(self, unicode: bool, wide: bool = False) -> str:
        if wide and self.work:
            return f"{glance.symbol(self.symbol, unicode)} {activities.label_for(self.work, unicode)}"
        who = f" {self.who}" if wide and self.who else ""
        warn = f" {glance.symbol('you', unicode)} {self.warn}" if self.warn else ""
        word = self.long if wide and self.long else self.word
        return f"{glance.symbol(self.symbol, unicode)} {word}{who}{warn}"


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


def _of_place(p: queue_places.Place, warned: dict[str, dict]) -> Note:
    if p.kind == "running" and p.work:
        return Note("now", _short(p.work.get("doing") or activities.doing(p.role)), work=p.work)
    if p.kind == "running":
        warnings = run_warnings.of_run(warned, p.activity.removeprefix("run:"))
        return Note("now", "running", p.role.replace("_", " "), warn=glance.warning_word(warnings))
    if p.kind == "next":
        return Note("waits", f"next {p.rank or '-'}", rank=p.rank if isinstance(p.rank, int) else 0)
    if p.kind == "waiting":
        return _wait(p.code, p.reason)
    now = _NOW_STAGES.get(p.stage)
    return Note("now", now) if now else _wait("merge_lane")


def of(snap: dict | None, tickets, alive: bool = True, warned: dict[str, dict] | None = None) -> dict[str, Note]:
    """Ticket id -> `Note`, from the saved queue snapshot, the one source for what runs. A stopped koi (`alive`
    False) runs nothing, whatever its last snapshot says. `warned`: `run_warnings.saved`, to mark the agents that may be stuck."""
    notes = {i: _of_place(p, warned or {}) for i, p in queue_places.places(snap).items()}
    if not alive:
        notes = {i: Note("waits", "stopped") if n.symbol == "now" else n for i, n in notes.items()}
    for t in tickets:
        if notes.get(t.id, Note("", "")).symbol == "now":
            continue
        if t.status == "done":
            notes[t.id] = Note("ok", "done")
        elif t.status == "dropped":
            notes[t.id] = Note("waits", "dropped")
        elif t.status == "paused":
            notes[t.id] = Note("waits", "paused")
        elif gates.open_gate(t):
            notes[t.id] = _wait("approval")
        elif t.status == "needs_human":
            notes[t.id] = Note("you", "you")
        elif sent_back.note(t) and (t.id not in notes or notes[t.id].rank):
            # a limit that holds it says more than this; a place in the queue stays as `rank`, for the order
            rank = notes[t.id].rank if t.id in notes else 0
            notes[t.id] = Note("waits", sent_back.short_note(t), rank=rank, long=sent_back.note(t))
    return notes


def with_waits(notes: dict[str, str], tickets) -> dict[str, str]:
    """`notes` of `koi get tickets -o json` (ticket id -> sentence) where a ticket held for an answer or an OK says so, unless
    an agent runs on it."""
    def wait(t) -> str:
        since = needs.answer_since(t)  # the host's local time already
        return f"waits for your answer since {since}" if since else times.localize(gates.wait_note(t))

    waits = {t.id: note for t in tickets if not notes.get(t.id, "").startswith("running") and (note := wait(t))}
    return {**notes, **waits}


# `koi get tickets` order: what needs you first, then closest to done; split, paused, done and dropped last.
_LS_FIRST = ("needs_human", "ready_to_merge", "testing", "review", "in_progress", "planned", "backlog")
_LS_LAST = ("split", "paused", "done", "dropped")


def ls_rank(statuses: tuple[str, ...]) -> dict[str, int]:
    """Status -> sort rank; a workflow's own stages sit by their pipeline position (later = earlier in the list)."""
    middle = [s for s in reversed(statuses) if s not in _LS_FIRST and s not in _LS_LAST]
    order = list(_LS_FIRST[:1]) + middle + list(_LS_FIRST[1:]) + list(_LS_LAST)
    return {s: i for i, s in enumerate(order)}
