"""Where a ticket's time went: its runs, merges and the waits between them as one list of steps.

Pure apart from `read`, which only reads the store (no git, so the dashboard's container can use it). The reason of a
past wait is not stored, so a waiting step says only that nothing ran. `koi describe` and the ticket view of the
dashboard show the same steps; `Step.label` is their one wording."""
from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from koi import reason_words

MIN_GAP_S = 60  # a shorter gap is koi's own tick, not a wait
ALL = 1000  # rows read per ticket


@dataclass
class Step:
    kind: str  # run | merge | waiting
    role: str | None
    start: str | None  # ISO; None when unknown
    end: str | None  # ISO; None when unknown or still running
    seconds: int | None  # None when the start or the end is unknown; up to now while it runs
    outcome: str
    cost: float | None  # None for steps without AI, and while a run's cost is not known yet
    attempt: int = 1  # 1 for the first run of this role, 2 for the next
    running: bool = False
    run_id: int | None = None

    @property
    def label(self) -> str:
        name = self.role or self.kind
        return f"{name}, try {self.attempt}" if self.attempt > 1 else name


@dataclass
class Times:
    steps: list[Step]
    working: int | None  # seconds in which at least one step ran; None when no step has a known duration
    waiting: int  # seconds of the waiting steps

    def to_dict(self) -> dict[str, Any]:
        return {"steps": [{**asdict(s), "label": s.label} for s in self.steps],
                "working": self.working, "waiting": self.waiting}


def merge_timings(decision: Any) -> dict[str, float]:
    """Seconds per part of a merge from its decision; {} for other or old decisions and malformed data."""
    if not isinstance(decision, dict) or decision.get("kind") != "merge":
        return {}
    data = decision.get("data")
    timings = data.get("timings") if isinstance(data, dict) else None
    if not isinstance(timings, dict):
        return {}
    return {k: v for k, v in timings.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _time(value: Any) -> dt.datetime | None:
    try:
        at = dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)


def _seconds(start: dt.datetime, end: dt.datetime) -> int:
    return max(0, round((end - start).total_seconds()))


def _run_step(r: Mapping[str, Any], attempt: int, now: dt.datetime) -> tuple[dt.datetime | None, dt.datetime | None, Step]:
    running = r["status"] == "running"
    start, end = _time(r["started_at"]), now if running else _time(r["ended_at"])
    if start and end:
        end = max(start, end)
    return start, end, Step(
        "run", r["role"], start and start.isoformat(), None if running or not end else end.isoformat(),
        _seconds(start, end) if start and end else None, "running" if running else reason_words.plain_code(r["outcome"] or r["status"]),
        None if running and not r["cost_usd"] else round(r["cost_usd"] or 0, 4), attempt, running, r["id"])


def _merge_step(d: Mapping[str, Any]) -> tuple[dt.datetime | None, dt.datetime | None, Step]:
    """A merge is recorded when it is done, so its start is that time minus its timings."""
    end, timings = _time(d.get("ts")), merge_timings(d)
    took = max(0.0, sum(timings.values()))
    start = end - dt.timedelta(seconds=took) if end and timings else None
    return start, end, Step("merge", None, start and start.isoformat(), end and end.isoformat(),
                            round(took) if start else None, "merged", None)


def build(runs: Iterable[Mapping[str, Any]], decisions: Iterable[Mapping[str, Any]], now: dt.datetime) -> Times:
    """The steps in order, a waiting step in every gap of a minute or more between them. Steps that overlap count once
    in `working`. After a step whose end is unknown no wait is claimed."""
    tries: Counter[str] = Counter()
    timed = []
    for r in sorted(runs, key=lambda r: r["id"]):
        tries[r["role"]] += 1
        timed.append(_run_step(r, tries[r["role"]], now))
    timed += [_merge_step(d) for d in decisions if d.get("kind") == "merge" and d.get("choice") == "merged"]
    first = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    timed.sort(key=lambda x: x[0] or x[1] or first)

    steps: list[Step] = []
    working = waiting = 0.0
    covered: dt.datetime | None = None  # the latest end so far
    open_end = False  # the step before has no known end
    for start, end, step in timed:
        if start and covered and not open_end and (start - covered).total_seconds() >= MIN_GAP_S:
            gap = _seconds(covered, start)
            waiting += gap
            steps.append(Step("waiting", None, covered.isoformat(), start.isoformat(), gap, "", None))
        steps.append(step)
        open_end = end is None
        if end is None:
            continue
        if start:
            working += max(0.0, (end - max(start, covered or start)).total_seconds())
        covered = max(covered or end, end)
    known = not steps or any(s.seconds is not None for s in steps)
    return Times(steps, round(working) if known else None, round(waiting))


def read(store, ticket_id: str, now: dt.datetime | None = None) -> Times:
    return build(store.runs(ticket_id, ALL), store.decisions(ticket_id, ALL), now or dt.datetime.now(dt.timezone.utc))
