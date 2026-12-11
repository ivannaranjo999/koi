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


SESSION_SECONDS = 5 * 3600  # length of the subscription session window
PACE_MARGIN = 0.1  # `even` pacing: usage may run this far ahead of the elapsed share of the window
PACE_SLOW_BAND = 0.2  # ...and this much further ahead still gets 1 agent


@dataclass
class Gate:
    allowed: int  # max agents that may be running at once right now
    reason: str
    resume_at: dt.datetime | None = None


class SubscriptionBudget:
    def __init__(self, cfg: Config, store: Store, fetch: Callable[[], usage_mod.Usage | None] = usage_mod.fetch,
                 max_age_s: int = 60, clock: Callable[[], dt.datetime] | None = None):
        self.cfg, self.store, self.fetch, self.max_age_s = cfg, store, fetch, max_age_s
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._cache: usage_mod.Usage | None = None
        self._cached_at = 0.0
        self.read_failures = 0  # consecutive real reads of /usage that returned nothing usable

    def usage(self, fresh: bool = False) -> usage_mod.Usage | None:
        if fresh or time.monotonic() - self._cached_at > self.max_age_s:
            self._cache = self.fetch()
            self._cached_at = time.monotonic()
            self.read_failures = 0 if self._cache is not None else self.read_failures + 1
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
        paced = self._pace_gate(u) if b.pace == "even" else None
        if paced and paced.allowed == 0:
            return paced
        if u.peak >= slow_at:
            return Gate(1, f"usage {u.summary()}: slowing to 1 agent")
        if paced:
            return paced
        return Gate(b.max_parallel, f"usage {u.summary()}")

    def _pace_gate(self, u: usage_mod.Usage) -> Gate | None:
        """`even` pacing on the 5-hour session window; None = on pace or timing unknown (act like burst)."""
        w = u.session
        if w is None or w.resets is None:
            return None
        now = self.clock()
        left = (w.resets - now).total_seconds()
        if left <= 0 or left > SESSION_SECONDS:
            return None
        elapsed = (1 - left / SESSION_SECONDS) * 100
        allowed = elapsed + PACE_MARGIN * 100
        if w.pct <= allowed:
            return None
        text = f"session {w.pct:.0f}% used but {elapsed:.0f}% of the window has passed"
        if w.pct <= allowed + PACE_SLOW_BAND * 100:
            return Gate(1, f"{text}: pacing to 1 agent")
        # wait until elapsed catches up enough to be only "slightly ahead" again (never past the reset)
        need = w.pct - (PACE_MARGIN + PACE_SLOW_BAND) * 100
        resume = w.resets - dt.timedelta(seconds=SESSION_SECONDS * (1 - min(need, 100) / 100))
        resume = min(max(resume, now + dt.timedelta(minutes=1)), w.resets)
        return Gate(0, f"{text}: pacing, waiting for the window to catch up", resume)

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


def tool_gate(cfg: Config, store: Store, tool: str, clock: Callable[[], dt.datetime] | None = None) -> Gate:
    """Gate for a run of a tool that is not billed to the Claude subscription (e.g. codex).

    `command`/`human` runs and subscription-billed tools (claude) are never gated here (allowed = max_parallel).
    API-billed tools stop at the API-style day/month caps on *their own* recorded cost (from `parse_usage`),
    and at the optional `tool_limits.<tool>.runs_per_day`. Runs are counted by `runs.tool` (NULL = claude)."""
    from koi import executors
    b = cfg.billing
    now = (clock or (lambda: dt.datetime.now(dt.timezone.utc)))()
    try:
        billing = executors.get(tool).needs.billing
    except executors.UnknownExecutorError:
        billing = "none"
    if billing != "api":
        return Gate(b.max_parallel, f"{tool}: not metered by koi")
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = day + dt.timedelta(days=1)
    month = _month_start(now)
    spent_day, spent_month = store.cost_since(day.isoformat(), tool), store.cost_since(month.isoformat(), tool)
    if spent_month >= b.per_month_usd:
        return Gate(0, f"{tool}: monthly cap reached (${spent_month:.2f} of ${b.per_month_usd:.2f})",
                    (month + dt.timedelta(days=32)).replace(day=1))
    if spent_day >= b.per_day_usd:
        return Gate(0, f"{tool}: daily cap reached (${spent_day:.2f} of ${b.per_day_usd:.2f})", tomorrow)
    cap = (cfg.tool_limits.get(tool) or {}).get("runs_per_day")
    if cap is not None:
        n = store.runs_since(day.isoformat(), tool)
        if n >= cap:
            return Gate(0, f"{tool}: {n} runs today, limit {cap} (tool_limits.{tool}.runs_per_day)", tomorrow)
    return Gate(b.max_parallel, f"{tool}: within limits")


def make(cfg: Config, store: Store):
    return ApiBudget(cfg, store) if cfg.billing.mode == "api" else SubscriptionBudget(cfg, store)
