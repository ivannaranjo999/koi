"""Idle jobs: work that costs no AI tokens, run when nothing better is going on.

Pure logic, no AI. A job is registered by name with a trigger (`paused`, `idle` or `every`) and a maximum
duration. `run_due` starts at most one due job per project and never while an agent run is active there.
State per job lives in the project store under `job:<name>` (JSON), results are store events of kind `job`.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Callable

WHENS = ("paused", "idle", "every")
COOLDOWN_HOURS = 1.0  # a `paused`/`idle` job without every_hours does not rerun more often than this


@dataclass
class Job:
    name: str
    title: str
    when: str  # paused: while koi waits for tokens | idle: nothing to run | every: every `every_hours`
    fn: Callable  # fn(engine, deadline: datetime) -> one-line result; long jobs should stop at `deadline`
    every_hours: float = 0.0  # `every`: the interval; `paused`/`idle`: minimum gap between runs (default 1 h)
    max_minutes: float = 10.0

    def __post_init__(self) -> None:
        if self.when not in WHENS:
            raise ValueError(f"job {self.name}: when must be one of {', '.join(WHENS)}")
        if self.when == "every" and self.every_hours <= 0:
            raise ValueError(f"job {self.name}: 'every' needs every_hours > 0")

    @property
    def gap_hours(self) -> float:
        return self.every_hours or COOLDOWN_HOURS

    def schedule_text(self) -> str:
        if self.when == "every":
            return f"every {self.every_hours:g} h"
        return f"when {self.when} (at most every {self.gap_hours:g} h)"


REGISTRY: dict[str, Job] = {}


def register(job: Job) -> Job:
    REGISTRY[job.name] = job
    return job


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _selfcheck(engine, deadline) -> str:
    n = len(engine.board.tickets())
    return f"ok ({n} tickets load)"


register(Job("selfcheck", "Check that the board loads", "every", _selfcheck, every_hours=24, max_minutes=1))


def _image_rebuild(engine, deadline) -> str:
    from koi import lifecycle

    if engine.cfg.runner.kind != "docker":
        return "not using the docker runner; nothing to do"
    return lifecycle.rebuild_stale_image(engine.cfg.runner.image)


register(Job("image_rebuild", "Rebuild a stale agent image", "idle", _image_rebuild, max_minutes=30))


# ------------------------------------------------------------------ state
def _key(name: str) -> str:
    return f"job:{name}"


def load_state(engine, name: str) -> dict:
    try:
        d = json.loads(engine.store.get(_key(name)) or "{}")
    except (json.JSONDecodeError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


def _save(engine, name: str, state: dict) -> None:
    engine.store.set(_key(name), json.dumps(state))


def _parse(s) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


def _iso(t: dt.datetime) -> str:
    return t.isoformat(timespec="seconds")


def enabled(engine, job: Job) -> bool:
    j = engine.cfg.jobs
    return bool(j.enabled) and job.name not in (j.disabled or [])


def _is_running(engine, job: Job, state: dict, now: dt.datetime) -> bool:
    """`running` is set while a job runs; one older than its limit (crashed koi) is stale."""
    if not state.get("running"):
        return False
    started = _parse(state.get("started"))
    return not started or now < started + dt.timedelta(minutes=job.max_minutes + 1)


def next_run(job: Job, state: dict, now: dt.datetime) -> dt.datetime | None:
    """When the schedule allows the next run (`every`: exact; `idle`/`paused`: earliest, if the trigger holds)."""
    last = _parse(state.get("last_run"))
    return last + dt.timedelta(hours=job.gap_hours) if last else (now if job.when == "every" else None)


def due(engine, job: Job, now: dt.datetime) -> bool:
    """The job is enabled, not running, past its gap, and its trigger holds."""
    if job.name not in REGISTRY or not enabled(engine, job):
        return False
    state = load_state(engine, job.name)
    if _is_running(engine, job, state, now):
        return False
    nxt = next_run(job, state, now)
    if nxt is not None and now < nxt:
        return False
    if job.when == "paused":
        return engine.usage_paused()
    if job.when == "idle":
        return not engine.store.active_runs() and not engine.candidates()
    return True


# ------------------------------------------------------------------ running
def _any_running(engine, now: dt.datetime) -> bool:
    return any(_is_running(engine, j, load_state(engine, j.name), now) for j in REGISTRY.values())


def _execute(engine, job: Job, now: dt.datetime) -> tuple[bool, str]:
    deadline = now + dt.timedelta(minutes=job.max_minutes)
    box: dict = {}

    def work() -> None:
        try:
            box["result"] = str(job.fn(engine, deadline)).strip().splitlines()[0:1]
        except BaseException as exc:  # a job must never take the loop down
            box["error"] = f"{type(exc).__name__}: {exc}"

    th = threading.Thread(target=work, name=f"koi-job-{job.name}", daemon=True)
    th.start()
    th.join(job.max_minutes * 60)
    if th.is_alive():
        return False, f"timed out after {job.max_minutes:g} min"
    if "error" in box:
        return False, box["error"]
    return True, (box["result"][0] if box.get("result") else "ok")


def _run(engine, job: Job, now: dt.datetime) -> str:
    state = load_state(engine, job.name)
    _save(engine, job.name, {**state, "running": True, "started": _iso(now)})
    ok, result = _execute(engine, job, now)
    state = {"last_run": _iso(now), "last_result": result, "last_ok": ok, "running": False}
    state["next_run"] = _iso(next_run(job, state, now)) if next_run(job, state, now) else None
    _save(engine, job.name, state)
    engine.store.event("job", f"{job.name}: {'ok' if ok else 'failed'}: {result}")
    return f"{job.name}: {'ok' if ok else 'failed'}: {result}"


def run_due(engine, now: dt.datetime | None = None, showing: Callable | None = None) -> str | None:
    """Run the first due job (at most one, none while an agent run is active). Returns its event text or None.
    `showing(kind, name=...)`: a context manager around the run, so the queue lists it (`Engine.showing`)."""
    now = now or utcnow()
    if not engine.cfg.jobs.enabled or engine.store.active_runs() or _any_running(engine, now):
        return None
    for job in list(REGISTRY.values()):
        if due(engine, job, now):
            with showing("job", name=job.name) if showing else nullcontext():
                return _run(engine, job, now)
    return None


def run_now(engine, name: str, now: dt.datetime | None = None) -> str:
    """Run a job ignoring its schedule (used by the CLI). Raises ValueError with a clear reason when refused."""
    now = now or utcnow()
    job = REGISTRY.get(name)
    if job is None:
        raise ValueError(f"unknown job {name!r} (known: {', '.join(sorted(REGISTRY)) or 'none'})")
    if not enabled(engine, job):
        raise ValueError(f"job {name} is disabled (jobs.enabled / jobs.disabled)")
    if engine.store.active_runs():
        raise ValueError("an agent run is active in this project; jobs never run alongside agents")
    if _any_running(engine, now):
        raise ValueError("another job is already running in this project")
    return _run(engine, job, now)


def status(engine, now: dt.datetime | None = None) -> list[dict]:
    now = now or utcnow()
    out = []
    for job in REGISTRY.values():
        st = load_state(engine, job.name)
        nxt = next_run(job, st, now)
        out.append({
            "name": job.name, "title": job.title, "schedule": job.schedule_text(),
            "enabled": enabled(engine, job), "running": _is_running(engine, job, st, now),
            "last_run": st.get("last_run"), "next_run": _iso(nxt) if nxt else None,
            "last_result": st.get("last_result"), "last_ok": st.get("last_ok"),
        })
    return out
