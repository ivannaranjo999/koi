"""Budget managers: decide how many agents may run right now.

SubscriptionBudget reads `/usage` (free) and keeps `reserve_for_me` of each window for the human.
ApiBudget sums recorded run costs against per-day and per-month caps.
"""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass
from typing import Callable

from koi import usage as usage_mod
from koi.config import Config
from koi.store import Store


@dataclass
class Gate:
    allowed: int  # max agents that may be running at once right now
    reason: str
    resume_at: dt.datetime | None = None


class SubscriptionBudget:
    def __init__(self, cfg: Config, store: Store, fetch: Callable[[], usage_mod.Usage | None] = usage_mod.fetch,
                 max_age_s: int = 60):
        self.cfg, self.store, self.fetch, self.max_age_s = cfg, store, fetch, max_age_s
        self._cache: usage_mod.Usage | None = None
        self._cached_at = 0.0

    def usage(self, fresh: bool = False) -> usage_mod.Usage | None:
        if fresh or time.monotonic() - self._cached_at > self.max_age_s:
            self._cache = self.fetch()
            self._cached_at = time.monotonic()
        return self._cache

    def gate(self, fresh: bool = False) -> Gate:
        b = self.cfg.billing
        u = self.usage(fresh)
        if u is None:
            return Gate(1, "usage unknown: running 1 agent at a time to be safe")
        stop_at = (1 - b.reserve_for_me) * 100
        slow_at = max(stop_at - b.slow_band * 100, 0)
        over = [w for w in u.windows if w.pct >= stop_at]
        if over:
            resets = [w.resets for w in over if w.resets]
            resume = max(resets) if resets else None
            return Gate(0, f"usage {u.summary()} reached the {stop_at:.0f}% line", resume)
        if u.peak >= slow_at:
            return Gate(1, f"usage {u.summary()}: slowing to 1 agent")
        return Gate(b.max_parallel, f"usage {u.summary()}")

    def ticket_over_budget(self, ticket_id: str) -> bool:
        return False

    def run_budget_usd(self, ticket_id: str) -> float | None:
        return None


def _month_start(now: dt.datetime) -> dt.datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


class ApiBudget:
    def __init__(self, cfg: Config, store: Store, clock: Callable[[], dt.datetime] | None = None):
        self.cfg, self.store = cfg, store
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))

    def spent(self) -> tuple[float, float]:
        now = self.clock()
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return self.store.cost_since(day.isoformat()), self.store.cost_since(_month_start(now).isoformat())

    def gate(self, fresh: bool = False) -> Gate:
        b = self.cfg.billing
        now = self.clock()
        today, month = self.spent()
        if month >= b.per_month_usd:
            nxt = (_month_start(now) + dt.timedelta(days=32)).replace(day=1)
            return Gate(0, f"monthly cap reached (${month:.2f} of ${b.per_month_usd:.2f})", nxt)
        if today >= b.per_day_usd:
            nxt = now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
            return Gate(0, f"daily cap reached (${today:.2f} of ${b.per_day_usd:.2f})", nxt)
        return Gate(b.max_parallel, f"spent ${today:.2f} today, ${month:.2f} this month")

    def warnings(self) -> list[str]:
        b = self.cfg.billing
        today, month = self.spent()
        out = []
        if today >= b.warn_at * b.per_day_usd:
            out.append(f"daily spend ${today:.2f} of ${b.per_day_usd:.2f}")
        if month >= b.warn_at * b.per_month_usd:
            out.append(f"monthly spend ${month:.2f} of ${b.per_month_usd:.2f}")
        return out

    def ticket_over_budget(self, ticket_id: str) -> bool:
        return self.store.cost_for_ticket(ticket_id) >= self.cfg.billing.per_ticket_usd

    def run_budget_usd(self, ticket_id: str) -> float | None:
        """Cap for a single run: what is left of the ticket's budget (passed as --max-budget-usd)."""
        left = self.cfg.billing.per_ticket_usd - self.store.cost_for_ticket(ticket_id)
        return max(round(left, 2), 0.01)


def make(cfg: Config, store: Store):
    return ApiBudget(cfg, store) if cfg.billing.mode == "api" else SubscriptionBudget(cfg, store)
