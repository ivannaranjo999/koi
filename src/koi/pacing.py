"""Pacing rules of the subscription windows: where koi pauses, where it goes on again, and which window it waits for.

koi pauses when a window is more than its limit ahead of the time passed, and goes on only when it is
`billing.pace_resume_margin` points under that limit (T-326). With one line for both, the first percent of a
fresh start paused koi again. `PaceHold` remembers the windows koi waits for, so the gate, the resume time and the
window rows all follow the same rule."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import TYPE_CHECKING

from koi import usage as usage_mod

if TYPE_CHECKING:
    from koi.config import Config

SESSION_SECONDS = 5 * 3600  # length of the subscription session window
WEEK_SECONDS = 7 * 86400  # length of the weekly window
PACE_MARGIN = 0.1  # `even` pacing: usage may run this far ahead of the elapsed share of the window
PACE_SLOW_BAND = 0.2  # ...and this much further ahead still gets 1 agent
EPS = 1e-6  # points: a resume time is computed from these numbers and must not miss its own line by rounding


def pace_lines(u: usage_mod.Usage, cfg: Config, now: dt.datetime | None = None) -> list[str]:
    """`week: 38% used, 14% passed, 24 ahead (limit +10)` per week window with a plausible reset time."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = []
    for w in u.weeks:
        if w.resets is None:
            continue
        left = (w.resets - now).total_seconds()
        if left <= 0 or left > WEEK_SECONDS:
            continue
        elapsed = (1 - left / WEEK_SECONDS) * 100
        ahead = w.pct - elapsed
        out.append(f"week: {w.pct:.0f}% used, {elapsed:.0f}% passed, {ahead:.0f} ahead "
                   f"(limit +{cfg.billing.pace_week_slow * 100:.0f})")
    return out


def resume_ahead(slow: float, margin: float) -> float:
    """Points ahead at which a waiting window goes on: `margin` points under the limit `slow` (a share), but never
    below "on pace", so that a margin larger than the limit cannot hold a window that is on pace."""
    return max(round(slow * 100 - margin, 6), 0.0)


def resume_time(w: usage_mod.Window, length_s: int, go: float, now: dt.datetime) -> dt.datetime:
    """When the window is only `go` points ahead if nothing more is used: at least a minute away, at most its reset."""
    at = w.resets - dt.timedelta(seconds=length_s * (1 - min(w.pct - go, 100) / 100))
    return min(max(at, now + dt.timedelta(minutes=1)), w.resets)


class PaceHold:
    """The windows koi waits for: key ("session", "week", "week 2") -> reset time of that window.

    Kept in the store, so a restart of koi during a pause does not go on too early."""

    KEY = "pace_hold"

    def __init__(self, store):
        self.store = store
        self.held: dict[str, dt.datetime] = {}
        try:
            data = json.loads(store.get(self.KEY) or "{}")
            self.held = {k: dt.datetime.fromisoformat(v) for k, v in data.items()}
        except (ValueError, TypeError, AttributeError, sqlite3.Error):
            pass

    def _save(self) -> None:
        try:
            self.store.set(self.KEY, json.dumps({k: v.isoformat() for k, v in self.held.items()}) if self.held else None)
        except sqlite3.Error:  # e.g. a read-only database: only a restart would notice
            pass

    def holds(self, key: str, w: usage_mod.Window, length_s: int, ahead: float | None, go: float) -> bool:
        """koi waits for this window, and it is still more than `go` points ahead. Changes nothing."""
        since = self.held.get(key)
        if since is None or w.resets is None or ahead is None:
            return False
        same = abs((w.resets - since).total_seconds()) < length_s / 2  # after the reset it is another window
        return same and ahead > go + EPS

    def update(self, key: str, w: usage_mod.Window, length_s: int, ahead: float, slow: float, go: float) -> bool:
        """Whether koi waits for this window now: from more than `slow` points ahead until at most `go`."""
        wait = ahead > slow + EPS or self.holds(key, w, length_s, ahead, go)
        if wait and key not in self.held or wait and self.held[key] != w.resets:
            self.held[key] = w.resets
            self._save()
        elif not wait and key in self.held:
            del self.held[key]
            self._save()
        return wait

    def clear(self) -> None:
        """A person said go on (`koi resume --force`): only the limit itself counts again."""
        if self.held:
            self.held = {}
            self._save()


def week_key(i: int) -> str:
    return "week" if i == 0 else f"week {i + 1}"
