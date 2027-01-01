"""Split ideas as groups: a parent in status `split` with its parts and how far they are.

Pure, one source for the dashboard's Split column, the SPLIT rows of `koi status`, the card of `koi get T-3`, the
dashboard's ticket view and `Board.split_summary`. A part counts as done when nobody works on it any more (done or
dropped), the rule by which the engine closes the parent."""

from __future__ import annotations

from dataclasses import dataclass

from koi import gates, sent_back
from koi.board import CLOSED, Ticket


def _closed(parts: list[Ticket]) -> int:
    return sum(p.status in CLOSED for p in parts)


def progress_text(parts: list[Ticket]) -> str:
    """`1 of 3 done` or `no parts found`: the one wording of a split ticket's progress."""
    return f"{_closed(parts)} of {len(parts)} done" if parts else "no parts found"


def summary_text(parts: list[Ticket]) -> str:
    """`split into T-122, T-123, 1 of 2 done` or `split, no parts found`: a split ticket in one line."""
    return f"split{' into ' + ', '.join(p.id for p in parts) if parts else ''}, {progress_text(parts)}"


def state_text(parts: list[Ticket]) -> str:
    """`its parts, 1 of 2 done`: what a split ticket waits for; without parts there is only the summary."""
    return f"its parts, {progress_text(parts)}" if parts else summary_text(parts)


def sentence(parts: list[Ticket]) -> str:
    """`Split into smaller tickets (1 of 2 done): it is done when they are.`: where a split ticket is, for its view on
    the dashboard."""
    return f"Split into smaller tickets ({progress_text(parts)}): it is done when they are."


def asks(t: Ticket) -> bool:
    """True when the work on this part stands still until a person acts."""
    return t.status == "needs_human" or bool(gates.open_gate(t))


@dataclass(frozen=True)
class Group:
    parent: Ticket
    parts: list[Ticket]

    @property
    def done(self) -> int:
        return _closed(self.parts)

    @property
    def text(self) -> str:
        return progress_text(self.parts)

    @property
    def asking(self) -> list[str]:
        """The ids of the parts that wait for a person."""
        return [p.id for p in self.parts if asks(p)]

    @property
    def asking_text(self) -> str:
        """`you: T-75 +1`: the first part that waits for a person and how many more do, empty without one. The views
        put their warning mark in front."""
        ids = self.asking
        return f"you: {ids[0]}" + (f" +{len(ids) - 1}" if len(ids) > 1 else "") if ids else ""

    def row(self) -> dict:
        """The group for the dashboard."""
        return {"id": self.parent.id, "done": self.done, "total": len(self.parts), "text": self.text,
                "asking": self.asking, "asking_text": self.asking_text,
                "parts": [{"id": p.id, "title": p.title, "status": sent_back.shown_status(p)} for p in self.parts]}


def _order(g: Group) -> tuple:
    share = g.done / len(g.parts) if g.parts else 0
    return -share, len(g.parts) - g.done, g.parent.priority, g.parent.number


def open_groups(tickets: list[Ticket]) -> list[Group]:
    """The split tickets with work left, the largest share done first, then the fewest parts left. A group whose last
    part is closed is not listed any more, also before the engine has closed its parent."""
    parts: dict[str, list[Ticket]] = {}
    for t in tickets:
        if parent := t.meta.get("parent"):
            parts.setdefault(str(parent), []).append(t)
    groups = [Group(t, parts.get(t.id, [])) for t in tickets if t.status == "split"]
    return sorted((g for g in groups if not g.parts or g.done < len(g.parts)), key=_order)
