"""The usage windows as bars, for `koi get usage` and `koi status` (docs/glance.md): name, bar, pace, state, reset,
and for a window that holds koi, when it starts again."""
from __future__ import annotations

import datetime as dt
import sqlite3
from types import SimpleNamespace

from koi import glance, textfmt, times
from koi.views.notes import WIDE

DAY = 86400


def windows(u, cfg=None, now: dt.datetime | None = None) -> list[dict]:
    """The rows of `budget.windows_info` for a usage reading. What they are judged by is the same for every project
    (`machine_billing.py`), so without a project they are read from koi.yaml."""
    from koi import machine_billing, paths
    from koi.budget import SubscriptionBudget
    from koi.config import BillingConfig
    from koi.pacing import PaceHold
    from koi.store import Store

    cfg = cfg or SimpleNamespace(billing=machine_billing.read() or BillingConfig())
    clock = lambda: now or dt.datetime.now(dt.timezone.utc)  # noqa: E731
    if not u:
        return []
    budget = SubscriptionBudget(cfg, {}, clock=clock)
    try:
        if paths.global_db().is_file():  # a window koi waits for is `stop` until it is far enough under the limit
            budget.pace_hold = PaceHold(Store(paths.global_db()))
    except (OSError, sqlite3.Error):
        pass
    return budget.windows_info(u)


def _time(iso) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(iso)).astimezone()
    except ValueError:
        return None


def again(w: dict, state: str) -> str:
    """When koi starts again, for a window that holds it: `17:24` today, else `Wed 17:24`; `-` for one that does not."""
    if state != "stop":
        return "-"
    return times.short(times.token(w.get("again"))) or "unknown"


def _reset(w: dict, now: dt.datetime, long: bool) -> str:
    """`02:59` within a day, else `Tue`; long: `today 02:59`, `Tue 23:07`. `?` when unknown."""
    at = _time(w.get("resets"))
    if at is None:
        return "?"
    if long:
        return f"{'today' if at.date() == now.astimezone().date() else f'{at:%a}'} {at:%H:%M}"
    return f"{at:%H:%M}" if (at - now).total_seconds() < DAY else f"{at:%a}"


def bar(pct: float | None, target: float | None, unicode: bool) -> str:
    """The bar with its number, always the same length."""
    return f"{glance.bar(pct, target, unicode=unicode)} {'?' if pct is None else f'{pct:.0f}%':>4}"


def cells(rows: list[dict], now: dt.datetime, unicode: bool, long: bool = False) -> list[tuple]:
    """(name, bar with number, target, pace, state, reset) for each window."""
    out, weeks = [], 0
    for w in rows:
        name = str(w.get("name") or "week")
        if name == "week":
            weeks += 1
            name = f"week {weeks}" if weeks > 1 else name  # a limit of one model has a week of its own
        target, ahead = w.get("target"), w.get("ahead")
        out.append((name, bar(w.get("pct"), target, unicode), "?" if target is None else f"{target:.0f}%",
                    "?" if ahead is None else f"{ahead:+.0f}" if round(ahead) else "0", glance.window_state(w),
                    _reset(w, now, long)))
    return out


def status_rows(rows: list[dict], now: dt.datetime, unicode: bool) -> list[tuple]:
    """The usage rows of `koi status`. The reading may be old there: a window that ended since has unknown usage."""
    fresh = [{"name": w.get("name"), "state": None} if (at := _time(w.get("resets"))) and at <= now else w for w in rows]
    return [(n, b, pace, state, f"resets {at}" if at != "?" else "reset unknown")
            for n, b, _, pace, state, at in cells(fresh, now, unicode)]


def render(u, cfg=None, full: bool = False, now: dt.datetime | None = None, above: str = "", below: str = "") -> str:
    """The whole screen of `koi get usage`: `above` (why koi is paused or slowed), the table once, `below` (settings)."""
    if not u:
        failed = "Could not read subscription usage (API key login, or the /usage format changed)."
        return "\n\n".join(p for p in (above, failed, below) if p)
    now = now or dt.datetime.now(dt.timezone.utc)
    long = textfmt.width() >= WIDE
    rows = windows(u, cfg, now)
    body = cells(rows, now, textfmt.symbols(), long)
    if not body:
        out = "No limits reported."
    else:
        if long:
            heads = ["", "USED", "TARGET", "PACE", "NOW"] + (["AGENTS"] if cfg else []) + ["RESETS"]
            most = cfg.billing.max_parallel if cfg else 0
            agents = {"ok": most, "slow": min(1, most), "stop": 0}
            shown = [(*c[:5], *([f"{agents.get(c[4], '?')} of {most}"] if cfg else []), c[5]) for c in body]
        else:
            heads, shown = ["", "USED", "PACE", "NOW", "RESETS"], [(*c[:2], *c[3:]) for c in body]
        if any(c[4] == "stop" for c in body):  # the column before the last, only while a window holds koi
            heads = [*heads[:-1], "STARTS AGAIN", heads[-1]]
            shown = [(*row[:-1], again(w, c[4]), row[-1]) for row, w, c in zip(shown, rows, body)]
        out = textfmt.table(heads, shown, right=[2, 3] if long else [2])
    if any(w.get("target") is not None for w in rows):
        out += f"\n{glance.BAR_LEGEND}"
    if full and u.raw:
        below = "\n\n".join(p for p in (below, textfmt.plain(u.raw.strip())) if p)
    return "\n\n".join(p for p in (above, out, below) if p)
