"""Cost helpers: the period bounds, the conflict totals and Telegram's `/usage` text.

`koi cost` is built by `views/cost.py`.

Every function returns plain text and never prints. `ops.py` re-exports every name; callers use `ops`."""

from __future__ import annotations

import datetime as dt

from koi.store import Store

PERIODS = ("today", "week", "month")


def period_start(period: str) -> dt.datetime:
    now = dt.datetime.now(dt.timezone.utc)
    starts = {"today": now.replace(hour=0, minute=0, second=0, microsecond=0),
              "week": now - dt.timedelta(days=7),
              "month": now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)}
    if period not in starts:
        raise ValueError(f"unknown period {period!r}; use one of {', '.join(PERIODS)}")
    return starts[period]


CONFLICT_KINDS = ("none", "auto", "resolver", "programmer")


def conflict_totals(store: Store, since_iso: str | None = None) -> dict[str, dict]:
    """{kind: {"count": n, "cost": usd}} for every conflict kind (zeros included)."""
    tot = {k: {"count": 0, "cost": 0.0} for k in CONFLICT_KINDS}
    for r in store.resolutions(since_iso):
        tot[r["kind"]]["count"] += 1
        tot[r["kind"]]["cost"] += r["cost"]
    return tot


def usage_text(*args, **kwargs) -> str:
    """Telegram's `/usage`: `views.chat.usage_text`."""
    from koi.views import chat

    return chat.usage_text(*args, **kwargs)
