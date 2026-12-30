"""The merge lane of Engine: one merge at a time, the other ready tickets wait for the slot. Memory only: nothing is
held after a restart."""

from __future__ import annotations

import datetime as dt


class MergeLaneMixin:
    def _retry_held(self) -> None:
        """A merge slot is free: this tick's `sync_remote` tries the held merges, not only after
        `fixed_values.REMOTE_SYNC_MINUTES`. A merge that finds no slot again is held again."""
        if self._lane_held:
            self._lane_held.clear()
            self._last_remote_sync = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
