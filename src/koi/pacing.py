"""Pacing rules of the subscription windows: the even pace, where koi pauses, where it goes on again, and which window
it waits for. `pace_of` is the one calculation; the gate, the resume time, the rows and the forecast all use it.

koi stops at its own line (`billing.reserve_for_me`), so the even pace ends there and not at 100%:
`target = share of the window passed * line`. Usage may run ahead of the target by an allowance, which is never more
than half of the points between the target and the line. So it shrinks to nothing at the reset, and a koi that always
works at the edge does not reach the line early and wait.

koi pauses above the allowance and goes on only `fixed_values.PACE_RESUME_MARGIN` points under it. With one line for
both, the first percent of a fresh start paused koi again. `PaceHold` remembers the windows koi waits for."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from dataclasses import dataclass

from koi import fixed_values, usage as usage_mod

SESSION_SECONDS = 5 * 3600  # length of the subscription session window
WEEK_SECONDS = 7 * 86400  # length of the weekly window
PACE_MARGIN = 0.1  # `even` pacing: the session may run this far ahead of its even pace at full speed
PACE_SLOW_BAND = 0.2  # ...and this much further ahead still gets 1 agent
LEFT_SHARE = 0.5  # the allowance is at most this share of the points between the target and the line
EPS = 1e-6  # points: a resume time is computed from these numbers and must not miss its own line by rounding


def stop_line(billing) -> float:
    """The used % where koi stops: the rest of each window is kept for the person."""
    return (1 - billing.reserve_for_me) * 100


def bands(name: str) -> tuple[float, float]:
    """The largest allowance of a window ("session" | "week") in points: full speed up to, 1 agent up to."""
    full, slow = (PACE_MARGIN, PACE_MARGIN + PACE_SLOW_BAND) if name == "session" else (
        fixed_values.PACE_WEEK_FULL, fixed_values.PACE_WEEK_SLOW)
    return full * 100, slow * 100


def share_passed(resets: dt.datetime | None, length_s: int, now: dt.datetime) -> float | None:
    """The share (0..1) of the window that has passed; None when its reset time is unknown or cannot be right."""
    left = (resets - now).total_seconds() if resets else 0
    return 1 - left / length_s if 0 < left <= length_s else None


@dataclass(frozen=True)
class Pace:
    """One window against its even pace. All numbers are points (percent of the window's usage) but `share`."""
    used: float
    share: float  # of the window that has passed, 0..1
    line: float  # koi stops here
    full_max: float  # the allowance before it shrinks
    slow_max: float
    margin: float  # `fixed_values.PACE_RESUME_MARGIN`

    @property
    def target(self) -> float:
        """The even pace: the used % that ends exactly at the line at the reset."""
        return self.share * self.line

    @property
    def ahead(self) -> float:
        return round(self.used - self.target, 9)  # 17 - 7 is 10, not 10.000000000000002

    @property
    def shown(self) -> tuple[int, int, int]:
        """Used %, even pace and points ahead as every surface shows them (usage table and pause sentence): whole
        points, and "ahead" is the difference of the two numbers beside it."""
        used, even = round(self.used), round(self.target)
        return used, even, used - even

    @property
    def slow(self) -> float:
        """1 agent up to this many points ahead, further ahead koi waits."""
        return round(min(self.slow_max, (self.line - self.target) * LEFT_SHARE), 9)

    @property
    def full(self) -> float:
        """Full speed up to this many points ahead; shrinks in step with `slow`."""
        return round(self.full_max * self.slow / self.slow_max, 9) if self.slow_max else 0.0

    @property
    def go(self) -> float:
        """A waiting window goes on at this many points ahead: the margin under `slow`, but never below "on pace", so
        that a margin larger than the allowance cannot hold a window that is on pace."""
        return max(self.slow - self.margin, 0.0)

    def resume_at(self, resets: dt.datetime, length_s: int, now: dt.datetime) -> dt.datetime:
        """When the window is only `go` points ahead if nothing more is used: at least a minute away, at most its reset.

        `target + go` only rises, so exactly one target fits: the inverse of `go`, which is the smallest of three."""
        paused = self.used + self.margin
        target = min(self.used, max(paused - self.slow_max, (paused - LEFT_SHARE * self.line) / (1 - LEFT_SHARE)))
        share = min(target / self.line, 1) if self.line > 0 else 1
        return min(max(resets - dt.timedelta(seconds=length_s * (1 - share)), now + dt.timedelta(minutes=1)), resets)


def pace_of(name: str, w: usage_mod.Window, billing, now: dt.datetime) -> Pace | None:
    """The pace of a "session" or "week" window; None when its timing is unknown."""
    share = share_passed(w.resets, length_of(name), now)
    if share is None:
        return None
    return Pace(w.pct, share, stop_line(billing), *bands(name), fixed_values.PACE_RESUME_MARGIN)


def length_of(name: str) -> int:
    return SESSION_SECONDS if name == "session" else WEEK_SECONDS


def forecast(name: str, w: usage_mod.Window, now: dt.datetime) -> float | None:
    """The used % at the reset if usage goes on as so far, or None when it cannot be told. It is over the stop line
    exactly when the window is ahead of its even pace."""
    share = share_passed(w.resets, length_of(name), now)
    return w.pct / share if share and w.pct > 0 else None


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

    def holds(self, key: str, w: usage_mod.Window, length_s: int, pace: Pace | None) -> bool:
        """koi waits for this window, and it is still more than `pace.go` points ahead. Changes nothing."""
        since = self.held.get(key)
        if since is None or w.resets is None or pace is None:
            return False
        same = abs((w.resets - since).total_seconds()) < length_s / 2  # after the reset it is another window
        return same and pace.ahead > pace.go + EPS

    def update(self, key: str, w: usage_mod.Window, length_s: int, pace: Pace) -> bool:
        """Whether koi waits for this window now: from more than `pace.slow` points ahead until at most `pace.go`."""
        wait = pace.ahead > pace.slow + EPS or self.holds(key, w, length_s, pace)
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
