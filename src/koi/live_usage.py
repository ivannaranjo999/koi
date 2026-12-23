"""Usage as Claude reports it inside a running agent's output, and the "limit reached" signal of a finished run.

Claude Code writes `rate_limit_event` lines to its stream-json: the used share and the reset time of the 5-hour and
the 7-day window, at every change. `/usage` can lag behind them by many minutes, so `SubscriptionBudget` takes the
higher of both for the same window. No engine imports; parsing never raises on unknown shapes.
"""

from __future__ import annotations

import datetime as dt
import json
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


def newest(old: Window | None, new: Window) -> Window:
    """Of two readings: the later window; for the same window the higher one (usage only grows inside a window)."""
    if old is None or old.resets is None:
        return new
    gap = (new.resets - old.resets).total_seconds()
    if abs(gap) <= SAME_WINDOW_S:
        return new if new.pct > old.pct else old
    return new if gap > 0 else old


def _merged(w: Window, live: Window | None, now: dt.datetime) -> Window:
    if live is None or live.resets <= now:
        return w
    if w.resets is not None and w.resets > now and abs((w.resets - live.resets).total_seconds()) > SAME_WINDOW_S:
        return w  # two different open windows (e.g. another account): trust `/usage`
    same = w.resets is None or w.resets > now
    return replace(w, pct=max(w.pct, live.pct) if same else live.pct, resets=w.resets if w.resets and same else live.resets)


def merge(u: Usage | None, live: dict[str, Window], now: dt.datetime) -> Usage | None:
    """`/usage` corrected with what agents saw. Only the session and the all-models week; None stays None."""
    if u is None or not live:
        return u
    return replace(u, session=_merged(u.session, live.get("session"), now) if u.session else None,
                   weeks=[_merged(w, live.get("week") if i == 0 else None, now) for i, w in enumerate(u.weeks)])
