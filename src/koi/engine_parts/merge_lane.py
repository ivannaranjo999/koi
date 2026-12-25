"""The merge lane of Engine: which full checks and merges wait because their files overlap.

A full check stays valid while what lands does not touch its ticket's files, so a check does not start while a merge
of the same files is in flight or held, and a merge does not start while a check of the same files is running.
No deadlock: a merge waits only for checks that are running (they end or time out); a check waits only for merges in
flight or held (a held merge waits for a check or for a free merge slot). Held merges go before new overlapping checks. Parked merges do not count (they can wait for hours),
and hotfix-lane tickets neither block nor wait (they land on the release branch). Memory only: nothing is held after
a restart."""

from __future__ import annotations

import datetime as dt

from koi import check_reuse, gitops, ticket_ids
from koi.board import BrokenTicketError, Ticket


class MergeLaneMixin:
    def _ticket_files(self, t: Ticket) -> set[str]:
        """Files the branch changes against its base (three-dot diff); empty when git cannot tell."""
        branch = t.meta.get("branch")
        if not branch:
            return set()
        try:
            return check_reuse.changed(self.cfg.repo, f"{self._base_ref(t)}...refs/heads/{branch}")
        except gitops.GitError:
            return set()

    def _lane_ticket(self, tid: str) -> Ticket | None:
        try:
            t = self.board.get(tid)
        except (KeyError, BrokenTicketError):
            return None
        return None if self._hotfix_lane(t) else t

    def _retry_held(self) -> None:
        """Make this tick's `sync_remote` retry the held merges, not only after `limits.remote_sync_minutes`."""
        if self._lane_held:
            self._last_remote_sync = dt.datetime.min.replace(tzinfo=dt.timezone.utc)

    def _lane_waiting(self) -> list[str]:
        """Held merges that can still merge. The others are forgotten: they must not hold any check."""
        for tid in sorted(self._lane_held, key=ticket_ids.sort_key):
            t = self._lane_ticket(tid)
            if (t is None or t.status != "ready_to_merge" or not t.meta.get("branch") or not self.cfg.git.auto_merge
                    or tid in self._parked_merge or self.ship_state(t)[1]):
                self._lane_held.discard(tid)
        return sorted(self._lane_held, key=ticket_ids.sort_key)

    def _overlapping(self, mine: set[str], ids: set[str]) -> list[str]:
        """Those of `ids` (hotfix lane aside) whose files overlap `mine`."""
        found = []
        for tid in sorted(ids, key=ticket_ids.sort_key):
            other = self._lane_ticket(tid)
            if other is not None and check_reuse.overlap(self.cfg.repo, mine, self._ticket_files(other)):
                found.append(tid)
        return found

    def _check_blocked_by(self, t: Ticket) -> list[str]:
        """Ids that must land or finish before t's full check starts."""
        if self._hotfix_lane(t):
            return []
        merging = {m for c in self._merges.values() for m in c["members"]} | set(self._lane_waiting())
        if self._landing:
            merging.add(str(self._landing))
        merging |= {str(r["ticket_id"]) for r in self.store.active_runs()
                    if r["role"] == "resolver" and r["ticket_id"]}
        for tid in list(merging):  # a ships_with group lands as one
            if (lead := self._lane_ticket(tid)) is not None:
                merging |= {m.id for m in self.ship_state(lead)[0]}
        others = (merging | self._checks) - {t.id}
        return self._overlapping(self._ticket_files(t), others) if others else []

    def _merge_blocked_by(self, members: list[Ticket]) -> list[str]:
        """Ids with a full check running now whose files overlap the members'."""
        others = self._checks - {m.id for m in members}
        if not others or any(self._hotfix_lane(m) for m in members):
            return []
        return self._overlapping(set().union(*(self._ticket_files(m) for m in members)), others)
