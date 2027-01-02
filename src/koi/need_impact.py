"""What an item of "Needs you" blocks: other tickets, a split parent, the next release, or nothing.

Pure: it reads the tickets and koi's last release check, never git, so the dashboard container (which has no
repository) gives the same answer as the CLI.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from koi import tool_requests
from koi.board import CLOSED, normalize_id

FULL, SHORT = 6, 3  # how many ticket ids a sentence and a table cell name before "and N more"
NOTHING = {"action": "optional"}  # why an item that does not wait blocks nothing


@dataclass(frozen=True)
class Impact:
    ticket: str = ""  # the open ticket the item itself holds; "" = the item blocks nothing
    tickets: tuple[str, ...] = ()  # other open tickets that cannot finish before it
    parents: tuple[str, ...] = ()  # split parents that stay open
    release: bool = False  # koi's last release check waits for it
    why_not: str = "no ticket waits for it"  # said when it blocks nothing

    @property
    def rank(self) -> int:
        """For sorting: 0 holds other work, 1 only its own ticket, 2 nothing."""
        return 2 if not self.ticket else 0 if self.tickets or self.parents or self.release else 1

    def _named(self, limit: int) -> str:
        ids = [*self.tickets, *(f"parent {p}" for p in self.parents)]
        more = len(ids) - limit
        out = ids if more <= 0 else [*ids[:limit], f"{more} more"]
        return ", ".join(out + (["the next release"] if self.release else []))

    @property
    def short(self) -> str:
        """For a table column BLOCKS."""
        return (self._named(SHORT), "this ticket", "nothing")[self.rank]

    @property
    def brief(self) -> str:
        """For one cell of `koi status`: `blocks T-166 +2`, `blocks release +1`, `blocks itself` or `blocks nothing`."""
        if self.rank == 0:
            held = [*(["release"] if self.release else []), *self.tickets, *self.parents]
            return f"blocks {held[0]}" + (f" +{len(held) - 1}" if held[1:] else "")
        return ("", "blocks itself", "blocks nothing")[self.rank]

    @property
    def detail(self) -> str:
        """For a labelled line `Blocks:`: `T-166, parent T-145`, `only this ticket` or `nothing: optional`."""
        return (self._named(FULL), "only this ticket", f"nothing: {self.why_not}")[self.rank]

    @property
    def text(self) -> str:
        """`detail` as a phrase: `blocks only this ticket`."""
        return f"blocks {self.detail}"


def release_waits_for(cfg, store) -> set[str]:
    """Tickets koi's last release check waits for. Empty with `git.release: manual`: then a person decides."""
    if cfg.git.release != "auto":
        return set()
    try:
        last = json.loads(store.get("release_last_decision") or "null")
    except json.JSONDecodeError:
        return set()
    if not isinstance(last, dict) or last.get("action") != "wait":
        return set()
    return {str(i) for i in last.get("waits_for") or []}


class Impacts:
    """The links between the open tickets of one project, read once for all its items."""

    def __init__(self, cfg, store, tickets) -> None:
        self.by_id = {t.id: t for t in tickets}
        self.release = release_waits_for(cfg, store)
        self.next: dict[str, set[str]] = {}  # ticket -> the open tickets that wait for it directly
        for t in tickets:
            if t.status in CLOSED:
                continue
            for dep in t.depends_on:
                self._link(dep, t.id)
            for other in t.ships_with:  # they merge only together, whichever of them names the other
                self._link(other, t.id)
                self._link(t.id, other)
            parent = self.by_id.get(normalize_id(str(t.meta.get("parent") or "")))
            if parent is not None and parent.status == "split":
                self._link(t.id, parent.id)

    def _link(self, first: str, then: str) -> None:
        if then in self.by_id and self.by_id[then].status not in CLOSED:
            self.next.setdefault(first, set()).add(then)

    def _behind(self, *tids: str) -> list[str]:
        """Every open ticket that waits for one of `tids`, directly or through another one, by number."""
        seen, todo = set(tids), list(tids)
        while todo:
            new = self.next.get(todo.pop(), set()) - seen
            seen |= new
            todo += new
        return sorted(seen - set(tids), key=lambda i: self.by_id[i].number)

    def of(self, need) -> Impact:
        """The impact of one `needs.Need`."""
        if names := need.raw.get("tool_names"):
            return self._of_tools(set(names))
        t = self.by_id.get(need.ticket)
        if t is None:
            return Impact()
        if not need.waits:
            return Impact(why_not=NOTHING.get(need.kind, Impact.why_not))
        if t.status in CLOSED:
            return Impact(why_not="its ticket is closed")
        behind = self._behind(t.id)
        parents = tuple(i for i in behind if self.by_id[i].status == "split")
        return Impact(t.id, tuple(i for i in behind if i not in parents), parents,
                      bool(self.release & {t.id, *behind}))

    def _of_tools(self, names: set[str]) -> Impact:
        """A row about project tools: it holds every ticket that waits for one of them."""
        held = [i for i, t in self.by_id.items() if names & set(tool_requests.waits(t))]
        if not held:
            return Impact()
        behind = self._behind(*held)
        parents = tuple(i for i in behind if self.by_id[i].status == "split")
        tickets = sorted({*held, *behind} - set(parents), key=lambda i: self.by_id[i].number)
        return Impact(held[0], tuple(tickets), parents, bool(self.release & {*held, *behind}))
