"""Cost helpers: the period bounds, and the conflict totals.

A day and a month start at local midnight. `day_start` and `month_start` are the one place for that:
the reports and the spending caps (`budget.py`) use them. Every bound is returned in UTC, like the stored run times.

`koi get cost` is built by `views/cost.py`.

Every function returns plain values and never prints."""

from __future__ import annotations

import datetime as dt

from koi.store import Store

PERIODS = ("today", "week", "month", "all")
_EVER = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def _midnight(day: dt.date) -> dt.datetime:
    """Local midnight of a date, in UTC. Each date gets its own offset, so DST changes are right."""
    return dt.datetime(day.year, day.month, day.day).astimezone().astimezone(dt.timezone.utc)


def day_start(now: dt.datetime, days: int = 0) -> dt.datetime:
    """When the local day of `now` began; `days=1` is when the next one begins."""
    return _midnight(now.astimezone().date() + dt.timedelta(days=days))


def month_start(now: dt.datetime, months: int = 0) -> dt.datetime:
    """When the local month of `now` began; `months=1` is when the next one begins."""
    today = now.astimezone().date()
    year, month = divmod(today.year * 12 + today.month - 1 + months, 12)
    return _midnight(dt.date(year, month + 1, 1))


def period_start(period: str, now: dt.datetime | None = None) -> dt.datetime:
    """The lower bound of a period for queries; `all` is before any run."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if period not in PERIODS:
        raise ValueError(f"unknown period {period!r}; use one of {', '.join(PERIODS)}")
    if period == "today":
        return day_start(now)
    if period == "week":
        return now - dt.timedelta(days=7)
    return month_start(now) if period == "month" else _EVER


def shown_since(store: Store, period: str, start: dt.datetime) -> str | None:
    """The time a report says it starts at: for `all` the first run of the project (None without runs)."""
    if period != "all":
        return start.isoformat()
    return store.db.execute("SELECT MIN(started_at) FROM runs").fetchone()[0]


def period_line(period: str, since: str | None) -> str:
    """`Period: month, since 2027-01-01`, with the local date."""
    if not since:
        return f"Period: {period}, no runs yet"
    return f"Period: {period}, since {dt.datetime.fromisoformat(since).astimezone():%Y-%m-%d}"


CONFLICT_KINDS = ("none", "auto", "resolver", "builder")


def conflict_totals(store: Store, since_iso: str | None = None) -> dict[str, dict]:
    """{kind: {"count": n, "cost": usd}} for every conflict kind (zeros included)."""
    tot = {k: {"count": 0, "cost": 0.0} for k in CONFLICT_KINDS}
    for r in store.resolutions(since_iso):
        tot[r["kind"]]["count"] += 1
        tot[r["kind"]]["cost"] += r["cost"]
    return tot
