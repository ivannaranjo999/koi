"""Budget managers: decide how many agents may run right now.

SubscriptionBudget reads `/usage` (free) and keeps `reserve_for_me` of each window for the human.
ApiBudget sums recorded run costs against per-day and per-month caps.
ToolOnlyBudget is for projects that never run claude; `tool_gate` holds the caps of every other tool.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from koi import glance, live_usage
from koi import usage as usage_mod
from koi.config import Config
from koi.store import Store


SESSION_SECONDS = 5 * 3600  # length of the subscription session window
WEEK_SECONDS = 7 * 86400  # length of the weekly window
PACE_MARGIN = usage_mod.PACE_MARGIN
PACE_SLOW_BAND = 0.2  # ...and this much further ahead still gets 1 agent


@dataclass
class Gate:
    allowed: int  # max agents that may be running at once right now
    reason: str
    resume_at: dt.datetime | None = None
    # structured, plain-language form for the dashboard / `koi status`
    kind: str = ""  # session_pace | week_pace | slow_band | stop_line | usage_unknown | api_cap | full
    message: str = ""  # short text with the numbers and the setting to change
    setting: str | None = None  # settings key that limited this gate (e.g. `billing.pace`), None if none
    numbers: str = ""  # the numbers behind a slow-down, comma style ("session 52% used, 41% of the window passed")
    # T-299: root cause (week_pace | session_pace | usage_line | unknown_usage | api_cap | "" = none) and,
    # for the subscription, one dict per window: name, pct, passed, ahead, full/slow margin points, resets
    cause: str = ""
    windows: list = field(default_factory=list)
    also: str = ""  # numbers of a second window that limits too (the stricter one is this gate)
    # T-377: the one window that causes this gate ("session" | "week" | "") and the stop line in % (None = unknown)
    window: str = ""
    line: int | None = None


CAUSE_OF_KIND = {"week_pace": "week_pace", "session_pace": "session_pace", "slow_band": "usage_line",
                 "stop_line": "usage_line", "usage_unknown": "unknown_usage", "api_cap": "api_cap"}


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


class SubscriptionBudget:
    def __init__(self, cfg: Config, store: Store, fetch: Callable[[], usage_mod.Usage | None] = usage_mod.fetch,
                 max_age_s: int = 60, clock: Callable[[], dt.datetime] | None = None,
                 probe: Callable[[], live_usage.LimitSignal | None] | None = None):
        self.cfg, self.store, self.fetch, self.max_age_s = cfg, store, fetch, max_age_s
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self._cache: usage_mod.Usage | None = None
        self._cached_at = 0.0
        self.read_failures = 0  # consecutive real reads of /usage that returned nothing usable
        self._streams: dict[str, Callable[[], list[Path]]] = {}  # project -> outputs of its running agents
        self.readings = live_usage.Readings(store, self.clock)
        self.probe = probe  # one tiny real request, for when `/usage` cannot be trusted; None = never
        self._probed_at = 0.0

    def watch(self, project: str, streams: Callable[[], list[Path]]) -> None:
        """Read usage from this project's running agents too: `/usage` can lag behind by many minutes."""
        self._streams[project] = streams

    def note_live(self, signal: live_usage.LimitSignal | None) -> None:
        self.readings.note(signal)

    def _read_live(self) -> None:
        paths: list[Path] = []
        for streams in list(self._streams.values()):
            try:
                paths += streams()
            except sqlite3.Error:  # a project that was removed: its store is closed
                continue
        self.readings.read(paths)

    def check_now(self, every_s: float = 0) -> None:
        """Ask Claude itself for the real numbers, at most once per `every_s` seconds."""
        if self.probe is None or (self._probed_at and time.monotonic() - self._probed_at < every_s):
            return
        self.usage()  # know what `/usage` says first: the request is newer
        self._probed_at = time.monotonic()
        self.note_live(self.probe())
        self._cached_at = 0.0

    def usage(self, fresh: bool = False) -> usage_mod.Usage | None:
        age = time.monotonic() - self._cached_at
        if fresh or not self._cached_at or age > self.max_age_s or usage_mod.ended_within(self._cache, self.clock(), age):
            read = self.fetch()
            self.read_failures = 0 if read is not None else self.read_failures + 1
            self._read_live()
            self._cache = self.readings.merge(read)
            self._cached_at = time.monotonic()
        return self._cache

    def gate(self, fresh: bool = False) -> Gate:
        g = self._gate(fresh)
        g.cause = CAUSE_OF_KIND.get(g.kind, "")
        u = self._cache
        if u is not None:
            g.windows = self.windows_info(u)
        return g

    def windows_info(self, u: usage_mod.Usage) -> list[dict]:
        """Each window for the speed details panel: used %, % of the window passed, points ahead, the bands and
        `state` (ok | slow | stop), judged on the exact numbers and the same lines as `_gate`."""
        b, now = self.cfg.billing, self.clock()
        stop_at = (1 - b.reserve_for_me) * 100
        out = []
        for name, w, length, full, slow in ([("session", u.session, SESSION_SECONDS, PACE_MARGIN, PACE_MARGIN + PACE_SLOW_BAND)]
                                            if u.session else []) + [
                ("week", w, WEEK_SECONDS, b.pace_week_full, b.pace_week_slow) for w in u.weeks]:
            left = (w.resets - now).total_seconds() if w.resets else 0
            passed = (1 - left / length) * 100 if 0 < left <= length else None
            exact = {"name": name, "pct": w.pct, "ahead": None if passed is None else w.pct - passed,
                     "full": full * 100, "slow": slow * 100, "resets": w.resets.isoformat() if w.resets else None}
            state = glance.window_state(exact, stop_at, max(stop_at - b.slow_band * 100, 0), b.pace in ("even", name))
            out.append({**exact, "pct": round(w.pct), "passed": None if passed is None else round(passed),
                        "ahead": None if passed is None else round(w.pct - round(passed)),
                        "full": round(full * 100), "slow": round(slow * 100), "state": state})
        return out

    def _gate(self, fresh: bool = False) -> Gate:
        b = self.cfg.billing
        u = self.usage(fresh)
        if u is None:
            return Gate(1, "usage unknown: running 1 agent at a time to be safe", kind="usage_unknown",
                        message="Slowed to 1 agent: koi could not read your Claude usage, so it plays safe",
                        numbers="koi could not read your Claude usage, so it plays safe")
        stop_at = (1 - b.reserve_for_me) * 100
        slow_at = max(stop_at - b.slow_band * 100, 0)
        over = [w for w in u.windows if w.pct >= stop_at]
        if over:
            resets = [w.resets for w in over if w.resets]
            # `/usage` may show the old window for a few seconds after it ended: look again soon, not at once
            resume = max(*resets, self.clock() + dt.timedelta(minutes=1)) if resets else None
            # the window that ends last is the real blocker (T-377)
            cause_w = max(over, key=lambda w: w.resets.timestamp() if w.resets else float("-inf"))
            stop = Gate(0, f"usage {u.summary(raw=True)} reached the {stop_at:.0f}% line", resume, "stop_line",
                        f"Paused: usage {u.summary(raw=True)} reached the {stop_at:.0f}% line "
                        f"(billing.reserve_for_me: {b.reserve_for_me * 100:.0f}% kept for you)",
                        setting="billing.reserve_for_me",
                        numbers=f"usage {u.summary(raw=True)} reached the {stop_at:.0f}% line",
                        window="session" if cause_w is u.session else "week", line=round(stop_at))
            paced, _ = self._pace_gate(u)
            if paced and paced.allowed == 0 and resume and paced.resume_at and paced.resume_at > resume:
                paced.also = "; ".join(x for x in (stop.numbers, paced.also) if x)
                return paced  # pacing holds koi longer than the line: name the blocker that ends last
            return stop
        paced, covered = self._pace_gate(u)
        if paced and paced.allowed == 0:
            return paced
        # the fixed slow-down line only looks at windows that pacing does not already cover
        rest = [w for w in u.windows if id(w) not in covered]
        fixed = max((w.pct for w in rest), default=0.0)
        if fixed >= slow_at:
            top = max(rest, key=lambda w: w.pct, default=None)  # None: pacing covers all, slow_at 0
            return Gate(1, f"usage {u.summary(raw=True)}: slowing to 1 agent", kind="slow_band",
                        message=f"Slowed to 1 of {b.max_parallel} agents: usage {u.summary(raw=True)} is within "
                                f"{b.slow_band * 100:.0f}% of the {stop_at:.0f}% line (billing.slow_band)",
                        setting="billing.slow_band",
                        numbers=f"usage {u.summary(raw=True)} is within {b.slow_band * 100:.0f}% of the {stop_at:.0f}% line",
                        window="" if top is None else "session" if top is u.session else "week",
                        line=None if top is None else round(stop_at))
        if paced:
            return paced
        return Gate(b.max_parallel, f"usage {u.summary(raw=True)}", kind="full",
                    message=f"Running all {b.max_parallel} agents: usage {u.summary(raw=True)}")

    def _pace_gate(self, u: usage_mod.Usage) -> tuple[Gate | None, set[int]]:
        """`even` pacing of the session (5 h) and/or week (7 d) windows, per `billing.pace`.
        Returns the most restrictive gate (None = on pace everywhere) and the ids of the windows whose
        timing is known, so the fixed slow-down line can skip them. A session above the margin with no reset
        time takes the slow lane (1 agent); up to the margin (0%: not started) it has no limit. A week acts like burst.
        """
        b = self.cfg.billing
        gates: list[Gate] = []
        covered: set[int] = set()
        if b.pace in ("even", "session") and u.session is not None:
            w = u.session
            if w.untimed:
                gates.append(Gate(1, f"session {w.pct:.0f}% used, reset time unknown: pacing to 1 agent",
                                  kind="session_pace",
                                  message=f"Slowed to 1 of {b.max_parallel} agents: session {w.pct:.0f}% used and "
                                          f"the reset time is unknown (billing.pace: {b.pace})",
                                  numbers=f"session {w.pct:.0f}% used, reset time unknown",
                                  setting="billing.pace", window="session"))
            else:
                g, known = self._pace_window("session", "window", w, SESSION_SECONDS, PACE_MARGIN,
                                                 PACE_MARGIN + PACE_SLOW_BAND, "session_pace")
                if known:
                    covered.add(id(w))
                if g:
                    gates.append(g)
        if b.pace in ("even", "week"):
            for w in u.weeks:
                g, known = self._pace_window("week", "week", w, WEEK_SECONDS, b.pace_week_full,
                                                 b.pace_week_slow, "week_pace")
                if known:
                    covered.add(id(w))
                if g:
                    gates.append(g)
        if not gates:
            return None, covered
        worst = min(gates, key=lambda g: (g.allowed, -(g.resume_at.timestamp() if g.resume_at else 0)))
        others = [g.numbers for g in gates if g is not worst and g.numbers]
        if others:  # both windows limit: the stricter one leads, the other is mentioned
            worst.also = "; ".join(others)
        return worst, covered

    def _pace_window(self, name: str, noun: str, w: usage_mod.Window, length_s: int,
                     full: float, slow: float, kind: str = "") -> tuple[Gate | None, bool]:
        """(gate or None when on pace, whether the window's timing is known and plausible)."""
        if w.resets is None:
            return None, False
        now = self.clock()
        left = (w.resets - now).total_seconds()
        if left <= 0 or left > length_s:
            return None, False
        elapsed = (1 - left / length_s) * 100
        if w.pct <= elapsed + full * 100:
            return None, True
        text = f"{name} {w.pct:.0f}% used but {elapsed:.0f}% of the {noun} has passed"
        setting = "billing.pace"
        numbers = f"{name} {w.pct:.0f}% used, {elapsed:.0f}% of the {noun} passed"
        if kind == "week_pace":
            text += f", {w.pct - elapsed:.0f} ahead (limit +{slow * 100:.0f})"
            numbers += f", {w.pct - elapsed:.0f} ahead (limit +{slow * 100:.0f})"
            setting = "billing.pace_week_slow"
        if w.pct <= elapsed + slow * 100:
            return Gate(1, f"{text}: pacing to 1 agent", kind=kind,
                        message=f"Slowed to 1 of {self.cfg.billing.max_parallel} agents: {text} "
                                f"(billing.pace: {self.cfg.billing.pace})", setting=setting,
                        numbers=numbers, window=name), True
        # wait until elapsed catches up enough to be only "slightly ahead" again (never past the reset)
        need = w.pct - slow * 100
        resume = w.resets - dt.timedelta(seconds=length_s * (1 - min(need, 100) / 100))
        resume = min(max(resume, now + dt.timedelta(minutes=1)), w.resets)
        return Gate(0, f"{text}: pacing, waiting for the {noun} to catch up", resume, kind,
                    f"Paused: {text}; waiting for the {noun} to catch up (billing.pace: {self.cfg.billing.pace})",
                    setting=setting, numbers=numbers, window=name), True

    @staticmethod
    def _named(u: usage_mod.Usage) -> list[tuple[str, usage_mod.Window]]:
        return ([("session", u.session)] if u.session else []) + [
            ("weekly" if len(u.weeks) == 1 else f"weekly {i + 1}", w) for i, w in enumerate(u.weeks)]

    def unknown_reset_windows(self, u: usage_mod.Usage) -> list[str]:
        """Names of windows whose missing reset time matters."""
        return [n for n, w in self._named(u) if w.untimed]

    def inconsistent_windows(self, u: usage_mod.Usage) -> list[str]:
        """Windows whose time left exceeds their stated span. Warning only, never drives pacing."""
        now = self.clock()
        return [n for n, w in self._named(u)
                if w.span_s and w.resets and (w.resets - now).total_seconds() > w.span_s]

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
            return Gate(0, f"monthly cap reached (${month:.2f} of ${b.per_month_usd:.2f})", nxt, "api_cap",
                        f"Paused: monthly cap reached (${month:.2f} of ${b.per_month_usd:.2f}, billing.per_month_usd)",
                        setting="billing.per_month_usd")
        if today >= b.per_day_usd:
            nxt = now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)
            return Gate(0, f"daily cap reached (${today:.2f} of ${b.per_day_usd:.2f})", nxt, "api_cap",
                        f"Paused: daily cap reached (${today:.2f} of ${b.per_day_usd:.2f}, billing.per_day_usd)",
                        setting="billing.per_day_usd")
        return Gate(b.max_parallel, f"spent ${today:.2f} today, ${month:.2f} this month", kind="full",
                    message=f"Running all {b.max_parallel} agents: spent ${today:.2f} today, ${month:.2f} this month")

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


class ToolOnlyBudget:
    """A project that never runs claude: nothing to wait for but each tool's own caps (`tool_gate`). Never reads `/usage`."""

    def __init__(self, cfg: Config, store: Store):
        self.cfg, self.store = cfg, store

    def gate(self, fresh: bool = False) -> Gate:
        return Gate(self.cfg.billing.max_parallel, "no Claude runs: per-tool caps only", kind="full")

    def ticket_over_budget(self, ticket_id: str) -> bool:
        return False

    def run_budget_usd(self, ticket_id: str) -> float | None:
        return None


def uses_claude(cfg: Config) -> bool:
    """claude is the project `tool`, the `fallback_tool` or the `tool` of a workflow stage."""
    from koi import executors, image_tools
    return executors.DEFAULT in image_tools.config_tools(cfg)


def tool_gate(cfg: Config, store: Store, tool: str, clock: Callable[[], dt.datetime] | None = None) -> Gate:
    """Gate for a run of any AI tool but claude, which waits for the budget of the project instead.

    Every such tool stops at the optional `tool_limits.<tool>.runs_per_day` and after it hit a usage limit of its own
    (`tool_hold`); API-billed ones also stop at the day/month caps on *their own* recorded cost (`parse_usage`).
    Runs are counted by `runs.tool` (NULL = claude). The reason always starts with the tool's name."""
    from koi import executors, tool_hold
    b = cfg.billing
    now = (clock or (lambda: dt.datetime.now(dt.timezone.utc)))()
    cap = (cfg.tool_limits.get(tool) or {}).get("runs_per_day")
    try:
        api = executors.get(tool).needs.billing == "api"
    except executors.UnknownExecutorError:
        api = False
    if tool in (executors.DEFAULT, "command", "human"):
        return Gate(b.max_parallel, f"{tool}: not metered by koi")
    if until := tool_hold.held_until(store, tool, now):
        return Gate(0, f"{tool}: usage limit reached", until)
    if not api and cap is None:
        return Gate(b.max_parallel, f"{tool}: not metered by koi")
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = day + dt.timedelta(days=1)
    if api:
        month = _month_start(now)
        spent_day, spent_month = store.cost_since(day.isoformat(), tool), store.cost_since(month.isoformat(), tool)
        if spent_month >= b.per_month_usd:
            return Gate(0, f"{tool}: monthly cap reached (${spent_month:.2f} of ${b.per_month_usd:.2f})",
                        (month + dt.timedelta(days=32)).replace(day=1))
        if spent_day >= b.per_day_usd:
            return Gate(0, f"{tool}: daily cap reached (${spent_day:.2f} of ${b.per_day_usd:.2f})", tomorrow)
    if cap is not None:
        n = store.runs_since(day.isoformat(), tool)
        if n >= cap:
            return Gate(0, f"{tool}: {n} runs today, limit {cap} (tool_limits.{tool}.runs_per_day)", tomorrow)
    return Gate(b.max_parallel, f"{tool}: within limits")


def make(cfg: Config, store: Store):
    if cfg.billing.mode == "api":
        return ApiBudget(cfg, store)
    return SubscriptionBudget(cfg, store) if uses_claude(cfg) else ToolOnlyBudget(cfg, store)
