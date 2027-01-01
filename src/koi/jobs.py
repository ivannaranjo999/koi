"""Idle jobs: work that costs no AI tokens, run when nothing better is going on.

Pure logic, no AI. A job is registered by name with a trigger (`paused`, `idle`, `every` or `asked`) and a maximum
duration. `run_due` starts at most one due job per project and never while an agent run is active there.
A job with `alongside` runs on a worker thread instead: it may run beside agents and never holds the loop.
State per job lives in the project store under `job:<name>` (JSON), results are store events of kind `job`.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from contextlib import nullcontext
from dataclasses import dataclass, replace
from typing import Callable


WHENS = ("paused", "idle", "every", "asked")
AFTER_YES = "after your yes"  # the schedule of an `asked` job
COOLDOWN_HOURS = 1.0  # a `paused`/`idle` job without every_hours does not rerun more often than this


@dataclass
class Job:
    name: str
    title: str
    when: str  # paused: while koi waits for tokens | idle: nothing to run | every: every `every_hours` | asked: once for a yes of the person
    fn: Callable  # fn(engine, deadline: datetime) -> one-line result; long jobs should stop at `deadline`
    every_hours: float = 0.0  # `every`: the interval; `paused`/`idle`: minimum gap between runs (default 1 h)
    max_minutes: float = 10.0
    alongside: bool = False  # on a worker thread, also while agents run; `fn` must not touch the store
    by_hand: Callable | None = None  # used instead of `fn` when a person starts the job
    asked: Callable | None = None  # only `asked`: asked(engine) -> the person's yes waits; only the running koi starts it
    tokens: bool = False  # uses a few AI tokens: not started while koi is paused or waits for usage

    def __post_init__(self) -> None:
        if self.when not in WHENS:
            raise ValueError(f"job {self.name}: when must be one of {', '.join(WHENS)}")
        if self.when == "every" and self.every_hours <= 0:
            raise ValueError(f"job {self.name}: 'every' needs every_hours > 0")
        if (self.when == "asked") != (self.asked is not None):
            raise ValueError(f"job {self.name}: `asked` needs a function that says whether someone asked")

    @property
    def gap_hours(self) -> float:
        return self.every_hours or COOLDOWN_HOURS

    def schedule_text(self) -> str:
        if self.when == "every":
            return f"every {self.every_hours:g} h"
        if self.when == "asked":
            return AFTER_YES
        return f"when {self.when} (at most every {self.gap_hours:g} h)"


class Later(RuntimeError):
    """Raised by a job that could not do its work now, through no fault of its own: tried again after `hours`."""

    def __init__(self, text: str, hours: float):
        super().__init__(text)
        self.hours = hours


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


def _project_tools(engine, deadline) -> str:
    from koi import tool_approval

    return tool_approval.job(engine, deadline)


def _project_tools_asked(engine) -> bool:
    from koi import tool_approval

    return tool_approval.asked(engine)


# Before the other image jobs: a person waits for it
register(Job("project_tools", "Build the project tools you approved", "asked", _project_tools, max_minutes=120,
             alongside=True, asked=_project_tools_asked))


def _image_rebuild(engine, deadline) -> str:
    from koi import agent_images

    if engine.cfg.runner.kind != "docker":
        return "not using the docker runner; nothing to do"
    return agent_images.rebuild_stale_image(engine.cfg.runner.image)


register(Job("image_rebuild", "Rebuild a stale agent image", "idle", _image_rebuild, max_minutes=30))


def _tool_update(engine, deadline) -> str:
    from koi import tool_update

    return tool_update.job(engine, deadline)


register(Job("tool_update", "Update the agent tools in the agent image", "every", _tool_update, every_hours=168,
             max_minutes=45, alongside=True, tokens=True))


def _image_refresh(engine, deadline) -> str:
    from koi import image_refresh

    return image_refresh.job(engine, deadline)


register(Job("image_refresh", "Refresh the agent image during a pause", "paused", _image_refresh, every_hours=24,
             max_minutes=45, alongside=True))


def _image_need(engine, deadline) -> str:
    from koi import image_need

    return image_need.look(engine.cfg)


register(Job("image_need", "Compare the language versions the project needs with the agent image", "every", _image_need,
             every_hours=24, max_minutes=5, alongside=True))


def _run_cleanup(engine, deadline) -> str:
    from koi import run_folders

    return run_folders.job(engine.cfg, deadline)


register(Job("run_cleanup", "Clean up old run folders", "every", _run_cleanup, every_hours=24, max_minutes=30,
             alongside=True))


def _home_cleanup(engine, deadline) -> str:
    from koi import home_cleanup

    return home_cleanup.job(engine.cfg, deadline)


register(Job("home_cleanup", "Clean up ~/.koi, Docker and old branches", "every", _home_cleanup, every_hours=24, max_minutes=10))


def _backup(engine, deadline, by_hand: bool = False) -> str:
    from koi import home_backup

    return home_backup.job(by_hand)


register(Job("backup", "Back up settings, boards and brains", "every", _backup, every_hours=24, max_minutes=10,
             alongside=True, by_hand=lambda engine, deadline: _backup(engine, deadline, by_hand=True)))


# ------------------------------------------------------------------ state
def _key(name: str) -> str:
    return f"job:{name}"


def saved_dict(store, key: str) -> dict:
    """The JSON object under a state key; {} when it is missing or damaged."""
    try:
        d = json.loads(store.get(key) or "{}")
    except (json.JSONDecodeError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


def load_state(engine, name: str) -> dict:
    return saved_dict(engine.store, _key(name))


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
    if job.asked:  # a yes to this one thing counts more than a list of jobs
        return True
    return job.name not in (engine.cfg.jobs.disabled or [])


def _is_running(engine, job: Job, state: dict, now: dt.datetime) -> bool:
    """`running` is set while a job runs; one older than its limit (crashed koi) is stale."""
    if not state.get("running"):
        return False
    started = _parse(state.get("started"))
    return not started or now < started + dt.timedelta(minutes=job.max_minutes + 1)


def next_run(job: Job, state: dict, now: dt.datetime) -> dt.datetime | None:
    """When the schedule allows the next run (`every`: exact; `idle`/`paused`: earliest, if the trigger holds)."""
    last = _parse(state.get("last_run"))
    if last and state.get("retry_hours"):
        return last + dt.timedelta(hours=state["retry_hours"])
    if job.asked:
        return None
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
    if job.tokens and engine.is_paused():
        return False
    if job.asked:
        return bool(job.asked(engine))
    if job.when == "paused":
        return engine.usage_paused()
    if job.when == "idle":
        return not engine.store.active_runs() and not engine.candidates()
    return True


# ------------------------------------------------------------------ running
def _any_running(engine, now: dt.datetime) -> bool:
    return any(_is_running(engine, j, load_state(engine, j.name), now) for j in REGISTRY.values())


def _start(engine, job: Job, now: dt.datetime) -> tuple[threading.Thread, dict]:
    """Mark the job running and start its thread; `box` gets `ok`, `result` and maybe `retry_hours`."""
    _save(engine, job.name, {**load_state(engine, job.name), "running": True, "started": _iso(now)})
    deadline = now + dt.timedelta(minutes=job.max_minutes)
    box: dict = {}

    def work() -> None:
        try:
            lines = str(job.fn(engine, deadline)).strip().splitlines()
            box.update(ok=True, result=lines[0] if lines else "ok")
        except Later as exc:
            box.update(ok=True, result=f"postponed: {exc}", retry_hours=exc.hours)
        except BaseException as exc:  # a job must never take the loop down
            box.update(ok=False, result=f"{type(exc).__name__}: {exc}")

    th = threading.Thread(target=work, name=f"koi-job-{job.name}", daemon=True)
    th.start()
    return th, box


def _finish(engine, job: Job, now: dt.datetime, box: dict) -> str:
    """Store the outcome of a job that was started at `now`; an empty `box` means it ran out of time."""
    ok, result = box.get("ok", False), box.get("result") or f"timed out after {job.max_minutes:g} min"
    state = {"last_run": _iso(now), "last_result": result, "last_ok": ok, "running": False}
    if box.get("retry_hours"):
        state["retry_hours"] = box["retry_hours"]
    nxt = next_run(job, state, now)
    state["next_run"] = _iso(nxt) if nxt else None
    _save(engine, job.name, state)
    text = f"{job.name}: {'ok' if ok else 'failed'}: {result}"
    engine.store.event("job", text)
    return text


def _run(engine, job: Job, now: dt.datetime) -> str:
    th, box = _start(engine, job, now)
    th.join(job.max_minutes * 60)
    return _finish(engine, job, now, {} if th.is_alive() else box)


def _workers(engine) -> dict:
    """Jobs of this engine on a worker thread: name -> (job, start time, thread, box)."""
    return engine.__dict__.setdefault("_job_workers", {})


def working(engine) -> list[tuple[str, str]]:
    """(name, start time) of the jobs whose worker thread runs right now (`Engine.activities`)."""
    return [(name, _iso(started)) for name, (_, started, th, _) in _workers(engine).items() if th.is_alive()]


def forget_workers(engine) -> None:
    """koi stops: the worker threads end with the process and nobody collects them."""
    _workers(engine).clear()


def _collect(engine, now: dt.datetime) -> str | None:
    """Store the outcome of worker jobs that ended (or ran out of time); a failure is told to the person."""
    text = None
    for name, (job, started, th, box) in list(_workers(engine).items()):
        if th.is_alive() and now < started + dt.timedelta(minutes=job.max_minutes):
            continue
        del _workers(engine)[name]
        text = _finish(engine, job, started, {} if th.is_alive() else box)
        state = load_state(engine, name)
        if not state.get("last_ok"):
            engine.notify(f"{engine.cfg.name}: {text}", kind="human_action")
    return text


def _forget_lost(engine) -> None:
    """An `asked` job runs only on a worker of this engine: one still marked running ended with the koi before."""
    for job in REGISTRY.values():
        if job.asked and job.name not in _workers(engine) and (state := load_state(engine, job.name)).get("running"):
            _save(engine, job.name, {**state, "running": False})


def run_due(engine, now: dt.datetime | None = None, showing: Callable | None = None) -> str | None:
    """Run the first due job (at most one; beside active agent runs only an `alongside` job). Returns the event text
    of a job that ended, or None. `showing(kind, name=...)`: a context manager around a run that holds the loop, so the
    queue lists it (`Engine.showing`); worker jobs are listed through `working`."""
    now = now or utcnow()
    ended = _collect(engine, now)
    _forget_lost(engine)
    if _any_running(engine, now):
        return ended
    busy = bool(engine.store.active_runs())
    for job in list(REGISTRY.values()):
        if (busy and not job.alongside) or not due(engine, job, now):
            continue
        if not job.alongside:
            with showing("job", name=job.name) if showing else nullcontext():
                return _run(engine, job, now)
        _workers(engine)[job.name] = (job, now, *_start(engine, job, now))
        return ended
    return ended


def run_now(engine, name: str, now: dt.datetime | None = None) -> str:
    """Run a job ignoring its schedule (used by the CLI). Raises ValueError with a clear reason when refused."""
    now = now or utcnow()
    job = REGISTRY.get(name)
    if job is None:
        raise ValueError(f"unknown job {name!r} (known: {', '.join(sorted(REGISTRY)) or 'none'})")
    if not enabled(engine, job):
        raise ValueError(f"job {name} is disabled (it is in jobs.disabled)")
    if job.asked:
        raise ValueError(f"job {name} starts by itself after your yes (koi get todo)")
    if engine.store.active_runs() and not job.alongside:
        raise ValueError("an agent run is active in this project; this job never runs alongside agents")
    if _any_running(engine, now):
        raise ValueError("another job is already running in this project")
    return _run(engine, replace(job, fn=job.by_hand or job.fn), now)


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
