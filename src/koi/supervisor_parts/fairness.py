"""Fair share of free agent slots between projects (T-519).

When slots are scarce, the scheduler starts the projects in turn: among candidates equal in bug flag, priority and
place in their project's queue, the project whose last start is longest ago goes first. A project that never started
goes before any that did, and the registered order decides only between those. The order lives in the supervisor's
memory, so after a restart it begins anew.
"""

from __future__ import annotations


class StartOrder:
    """Counts starts across projects: `_last[name]` is the number of the project's most recent start."""

    def __init__(self) -> None:
        self._seq = 0
        self._last: dict[str, int] = {}

    def started(self, name: str) -> None:
        """A run of project `name` started (its slot is taken now)."""
        self._seq += 1
        self._last[name] = self._seq

    def key(self, name: str, index: int) -> tuple[int, int]:
        """Sort part of a project: 0 for one that never started, else its last start's number; `index` (registered
        order) breaks ties. Smaller goes first."""
        return (self._last.get(name, 0), index)

    def sorted_engines(self, engines: list, index: dict[str, int]) -> list:
        """`engines` in fair order; `index` maps each project name to its registered position."""
        return sorted(engines, key=lambda e: self.key(e.cfg.name, index[e.cfg.name]))


class FairnessMixin:
    """Supervisor's side of the fair order: every start that succeeded moves its project back (T-519)."""

    start_order: StartOrder  # created by the hub (Supervisor.__init__)

    def _note_starts(self, e, n: int = 1) -> None:
        for _ in range(n):
            self.start_order.started(e.cfg.name)
