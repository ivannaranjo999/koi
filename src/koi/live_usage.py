"""Usage as Claude reports it inside a running agent's output, and the "limit reached" signal of a finished run.

Claude Code writes `rate_limit_event` lines to its stream-json: the used share and the reset time of the 5-hour and
the 7-day window, at every change. `/usage` can lag behind them by many minutes; `Readings` decides which one counts. No engine imports; parsing never raises on unknown shapes.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from koi.usage import Usage, Window

TAIL_BYTES = 1_000_000  # the newest event is near the end; never read a whole long transcript every minute
SAME_WINDOW_S = 600  # reset times closer than this name the same window (`/usage` rounds to minutes)
_KINDS = {"five_hour": "session", "seven_day": "week"}


@dataclass
class LimitSignal:
    windows: dict[str, Window]  # "session" | "week" -> used % and reset time
    rejected: bool = False  # Claude refused the request because a limit is reached
    resets: dt.datetime | None = None  # when the limit that refused it ends


def _when(value) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(float(value), dt.timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def from_event(event: dict) -> LimitSignal | None:
    """The signal of one `rate_limit_event`, None for anything else."""
    info = event.get("rate_limit_info") if event.get("type") == "rate_limit_event" else None
    if not isinstance(info, dict):
        return None
    windows = {}
    unified = info.get("unifiedWindows")
    for key, w in (unified.items() if isinstance(unified, dict) else ()):
        resets = _when(w.get("resetsAt")) if isinstance(w, dict) else None
        if key in _KINDS and resets and isinstance(w.get("utilization"), (int, float)):
            windows[_KINDS[key]] = Window(round(float(w["utilization"]) * 100, 1), resets)
    rejected = info.get("status") == "rejected" and not info.get("isUsingOverage")
    return LimitSignal(windows, rejected, _when(info.get("resetsAt")) if rejected else None)


def read_tail(path: Path) -> LimitSignal | None:
    """The newest signal in a stream-json file that may still be growing."""
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(f.tell() - TAIL_BYTES, 0))
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if b'"rate_limit_event"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:  # cut by the tail, or still being written
            continue
        signal = from_event(event) if isinstance(event, dict) else None
        if signal:
            return signal
    return None


def _same(a: dt.datetime | None, b: dt.datetime | None) -> bool:
    return a is not None and b is not None and abs((a - b).total_seconds()) <= SAME_WINDOW_S


class Readings:
    """What agents (and `usage.probe`) saw, next to `/usage`, each with the time its value was first seen.

    `/usage` can be wrong for a long time, in both directions: it lags behind running agents, and after a usage reset
    given by Anthropic it went on showing the old numbers under the same reset time (2026-12-23). Of two values for the
    same window the higher one counts, except when the lower one is a real request seen after `/usage` last changed.
    Kept in the store, so a restart of koi does not fall back to a stale `/usage`."""

    KEY = "usage_readings"

    def __init__(self, store, clock):
        self.store, self.clock = store, clock
        self.live: dict[str, tuple[Window, dt.datetime]] = {}
        self.cli: dict[str, tuple[Window, dt.datetime]] = {}  # `/usage`
        self._streams: dict[Path, dict[str, Window]] = {}  # last signal per output: an unchanged one is no news
        try:
            data = json.loads(store.get(self.KEY) or "{}")
            for name, into in (("live", self.live), ("cli", self.cli)):
                for k, (pct, resets, at) in data.get(name, {}).items():
                    into[k] = (Window(pct, dt.datetime.fromisoformat(resets) if resets else None),
                               dt.datetime.fromisoformat(at))
        except (ValueError, TypeError, AttributeError, sqlite3.Error):
            self.live, self.cli = {}, {}

    def _save(self) -> None:
        def dump(d):
            return {k: (w.pct, w.resets and w.resets.isoformat(), at.isoformat()) for k, (w, at) in d.items()}

        try:
            self.store.set(self.KEY, json.dumps({"live": dump(self.live), "cli": dump(self.cli)}))
        except sqlite3.Error:  # e.g. a read-only database: only a restart would notice
            pass

    def note(self, signal: LimitSignal | None) -> None:
        """A real request's numbers, seen now. Only an older window does not replace what is known."""
        for name, w in (signal.windows if signal else {}).items():
            old = self.live.get(name)
            if old and old[0].resets and not _same(old[0].resets, w.resets) and w.resets < old[0].resets:
                continue
            self.live[name] = (w, self.clock())
        if signal and signal.windows:
            self._save()

    def read(self, paths: list[Path]) -> None:
        """The outputs of running agents. Of several new readings in one round the higher one counts."""
        fresh: dict[str, Window] = {}
        for path in paths:
            signal = read_tail(path)
            if signal is None or self._streams.get(path) == signal.windows:
                continue
            self._streams[path] = signal.windows
            for name, w in signal.windows.items():
                old = fresh.get(name)
                if old is None or (w.pct > old.pct if _same(old.resets, w.resets) else w.resets > old.resets):
                    fresh[name] = w
        self.note(LimitSignal(fresh))

    def merge(self, u: Usage | None) -> Usage | None:
        """`/usage` corrected with the real requests. Only the session and the all-models week; None stays None."""
        if u is None:
            return None
        named = {"session": u.session, "week": u.weeks[0] if u.weeks else None}
        now, changed = self.clock(), False
        for name, w in named.items():
            old = self.cli.get(name)
            if w and not (old and old[0].pct == w.pct and (_same(old[0].resets, w.resets) or old[0].resets == w.resets)):
                self.cli[name], changed = (w, now), True
        if changed:
            self._save()
        return replace(u, session=self._merged("session", u.session, now) if u.session else None,
                       weeks=[self._merged("week", w, now) if i == 0 else w for i, w in enumerate(u.weeks)])

    def _merged(self, name: str, w: Window, now: dt.datetime) -> Window:
        live, at = self.live.get(name, (None, None))
        if live is None or live.resets <= now:
            return w
        if w.resets is not None and not _same(w.resets, live.resets):  # two windows: the later one is the open one
            return w if w.resets > live.resets else replace(w, pct=live.pct, resets=live.resets)
        if live.pct >= w.pct or at > self.cli[name][1]:
            return replace(w, pct=live.pct, resets=w.resets or live.resets)
        return w


def corrected(u: Usage | None) -> Usage | None:
    """For the CLI: `/usage` with what the running koi learned from real requests, so both show the same numbers."""
    from koi import paths
    from koi.store import Store

    if u is None or not paths.global_db().is_file():
        return u
    try:
        return Readings(Store(paths.global_db()), lambda: dt.datetime.now(dt.timezone.utc)).merge(u)
    except (OSError, sqlite3.Error):
        return u
