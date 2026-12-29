"""The routines registry: one read-only list of everything koi does on its own.

Pure logic, no AI (only the weekly architecture review files a ticket that an agent then works on).
`overview` describes every idle job (`koi.jobs`) and every engine routine (brain upkeep, daily
digest, weekly overhead line, release check, branch refresh, test sweep, ...) with its schedule, whether it is on
(and if not, why and which setting turns it on), when it last ran and when it should run next. Engine routines
write their outcome with `report` (store key `routine:<name>`, JSON); jobs keep their own `job:<name>` state.
Deploys (`deploy-<env>`, `koi.deploy_jobs`) and data fetches (`data-<source>`, `koi.remote_data_jobs`) are listed and queued here too.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Callable

from koi import arch_review, ci_results, deploy_jobs, jobs, remote_data_jobs

GRACE_HOURS = 1.0  # overdue = next run passed by more than half the interval plus this
SINCE_KEY = "watched_since"  # store key: {name: when koi first saw this routine switched on}, JSON


@dataclass
class Routine:
    name: str
    title: str
    trigger: str  # human text: when it runs
    enabled_fn: Callable  # enabled_fn(cfg) -> (enabled, reason, setting_key or None)
    every_hours: float | None = None  # None: event-driven or conditional, never "overdue"
    runnable: bool = False  # safe to start by hand (`run`)
    kinds: tuple[str, ...] = ()  # store event kinds this routine writes (for `history`)
    interval_fn: Callable | None = None  # interval_fn(cfg) -> hours; only for next_run (never overdue/never ran)
    since_key: str = ""  # store key: when koi could first run it; the first run is one interval later, not at once


def _on(why: str, key: str | None):
    return lambda cfg: (True, why, key)


def _flag(ok: bool, key: str, on: str):
    return (True, on, key) if ok else (False, f"off: {key} is false", key)


def _brain(cfg):
    return _flag(cfg.brain.enabled, "brain.enabled", "on: brain.enabled")


def _release(cfg):
    if cfg.git.release == "auto":
        return True, "on: git.release is auto", "git.release"
    return False, "off: git.release is manual (decisions are recorded, nothing is released)", "git.release"


def _refresh(cfg):
    return _flag(cfg.git.integrate_early, "git.integrate_early", "on: git.integrate_early")


def _sweep(cfg):
    return _flag(cfg.sweep.enabled, "sweep.enabled", "on: sweep.enabled")


def _fallback(cfg):
    if cfg.fallback_tool:
        return True, f"on: fallback_tool is {cfg.fallback_tool}", "fallback_tool"
    return False, "not configured: no fallback_tool", "fallback_tool"


def _image(cfg):
    if cfg.runner.kind != "docker":
        return False, "off: runner.kind is not docker", "runner.kind"
    j = cfg.jobs
    if not j.enabled:
        return False, "off: jobs.enabled is false", "jobs.enabled"
    if "image_rebuild" in (j.disabled or []):
        return False, "off: image_rebuild is in jobs.disabled", "jobs.disabled"
    return True, "on: docker runner and the image_rebuild job", "jobs.disabled"


def _architecture(cfg):
    return _flag(cfg.architecture_review.enabled, "architecture_review.enabled", "on: architecture_review.enabled")


ROUTINES: list[Routine] = [
    Routine("brain_upkeep", "Brain upkeep and code skeleton", "every tick while paused, and after each merge "
            "(at most every 10 min, only when HEAD changed)", _brain, runnable=True, kinds=("brain_maint", "brain_error")),
    Routine("daily_digest", "Daily digest", "once a day after 08:00 local, at most every 20 h, only if something "
            "happened (so no fixed interval)", _on("always on", None), kinds=("digest", "digest_failed")),
    Routine("weekly_overhead", "Weekly overhead line in the brain log", "every 7 days", _brain,
            every_hours=168, kinds=("overhead_weekly_failed",)),
    Routine(arch_review.NAME, "Weekly architecture review (uses tokens)", "every 7 days: files a review ticket for one "
            "strong-model run, unless no code changed or the last review is still open", _architecture,
            every_hours=arch_review.EVERY_HOURS, runnable=True, kinds=(arch_review.NAME,), since_key=arch_review.SINCE_KEY),
    Routine("auto_release", "Release check and automatic release", "each tick (releases only when the work "
            "branch or the merged tickets changed)", _release, kinds=("release_check", "release_check_error", "release_failed")),
    Routine(ci_results.NAME, "Test results on the git host", "a few minutes after koi pushed the work branch or a release, "
            "then every 10 min until the result is there, hourly while the tests fail",
            _on("always on; does nothing without tests on GitHub", None), runnable=True,
            kinds=(ci_results.NAME, "ci_results_error")),
    Routine("branch_refresh", "Refresh in-flight ticket branches", "after a merge and once after a restart",
            _refresh, kinds=("integrate_error",)),
    Routine("test_sweep", "Test sweep of the work and release branches", "while paused with no agent running, "
            "each branch at most every sweep.interval_h", _sweep, kinds=("sweep", "sweep_skipped", "sweep_error"),
            interval_fn=lambda cfg: cfg.sweep.interval_h),
    Routine("fallback_tool", "Fallback tool while the usage gate is closed", "when the primary tool's usage "
            "gate is closed", _fallback),
    Routine("image_rebuild_after_release", "Hold browser roles while a stale agent image is rebuilt",
            "when uiux/builder would start on a stale image", _image),
]
BY_NAME = {r.name: r for r in ROUTINES}


# ------------------------------------------------------------------ state
def _key(name: str) -> str:
    return f"routine:{name}"


def _now(now=None) -> dt.datetime:
    return now or dt.datetime.now(dt.timezone.utc)


def _iso(t: dt.datetime) -> str:
    return t.isoformat(timespec="seconds")


def _parse(s) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None
    return t.replace(tzinfo=dt.timezone.utc) if t and t.tzinfo is None else t


def load_state(engine, name: str) -> dict:
    try:
        d = json.loads(engine.store.get(_key(name)) or "{}")
    except (json.JSONDecodeError, TypeError):
        d = {}
    return d if isinstance(d, dict) else {}


BAD_OUTCOMES = ("unverified", "skipped", "failed")
OUTCOME_PREFIX = "outcome:"  # store key per routine: {"kind", "n" (bad in a row), "why"}


def outcome(engine, name: str, kind: str, why: str = "") -> None:
    """Streak of bad outcomes (`unverified`/`skipped`/`failed`) per routine, no AI (T-305). A bad outcome adds one;
    `ok` resets the streak and drops the routine's health alert. Kind `code` (a failure caused by the
    project's code, not by koi) leaves the streak alone. At `auto_ideas.outcome_streak` in a row the engine's per-tick
    outcome scan (`Engine._scan_outcomes`) raises the alert (`autoideas.outcome_alerts`). Never raises."""
    try:
        key = OUTCOME_PREFIX + name
        try:
            old = json.loads(engine.store.get(key) or "{}")
        except (ValueError, TypeError):
            old = {}
        n = int(old.get("n") or 0) if isinstance(old, dict) else 0
        why = " ".join(str(why).split())[:200]
        if kind in BAD_OUTCOMES:
            n += 1
            engine.store.set(key, json.dumps({"kind": kind, "n": n, "why": why}))
        elif kind == "code":
            pass  # a code-caused failure (e.g. a release refused by its checks): leaves the streak as it is
        elif n:
            engine.store.set(key, json.dumps({"kind": "ok", "n": 0, "why": ""}))
            from koi import autoideas
            autoideas.drop_alert(engine.store, f"outcome:{name}")
    except Exception:  # noqa: BLE001
        pass


def report(engine, name: str, ok: bool, result: str = "", duration_s: float | None = None, now=None,
           kind: str | None = None) -> None:
    """Record that routine `name` ran, and its outcome kind (`ok`, or `unverified`/`skipped`/`failed`; default: failed
    when not ok, skipped when the result starts with "skipped", else ok). Never raises."""
    if kind is None:
        kind = "failed" if not ok else ("skipped" if str(result).lower().startswith("skipped") else "ok")
    outcome(engine, name, kind, result)
    try:
        st = {"last_run": _iso(_now(now)), "last_ok": bool(ok), "duration_s": duration_s,
              "last_result": " ".join(str(result).split())[:300] if ok else load_state(engine, name).get("last_result"),
              "last_error": None if ok else " ".join(str(result).split())[:300]}
        engine.store.set(_key(name), json.dumps(st))
    except Exception:  # noqa: BLE001
        pass


def _switched_on(engine) -> dict[str, bool]:
    """Every job and routine with a fixed interval: is it on?"""
    on = {job.name: jobs.enabled(engine, job) for job in jobs.REGISTRY.values() if job.when == "every"}
    return on | {r.name: bool(r.enabled_fn(engine.cfg)[0]) for r in ROUTINES if r.every_hours and not r.since_key}


def _stamps(engine, now=None) -> tuple[dict[str, str], bool]:
    """(when koi first saw each routine switched on, with now for the new ones; whether that differs from what is saved).
    "never ran" needs a full interval since then, so a routine that an update brings or a person turns on is not reported
    at once. Names this koi does not know are kept: the CLI, the dashboard and the supervisor may run different versions."""
    try:
        saved = json.loads(engine.store.get(SINCE_KEY) or "{}")
    except (ValueError, TypeError):
        saved = {}
    stamps = {k: v for k, v in saved.items() if _parse(v)} if isinstance(saved, dict) else {}
    for name, on in _switched_on(engine).items():
        if on:
            stamps.setdefault(name, _iso(_now(now)))
        else:
            stamps.pop(name, None)
    return stamps, stamps != saved


def watch(engine, now=None) -> None:
    """Save the stamps; the running koi does it at every tick. Reports (`overview`) only read them."""
    stamps, changed = _stamps(engine, now)
    if changed:
        engine.store.set(SINCE_KEY, json.dumps(stamps))


# ------------------------------------------------------------------ view
def _chip(enabled: bool, last_ok, last_run, nxt, interval_h, since, now) -> str:
    if not enabled:
        return "off"
    if last_ok is False:
        return "failing"
    if not interval_h:
        return "ok"
    if not last_run:
        return "never ran" if now - since > dt.timedelta(hours=interval_h) else "ok"
    if nxt and now > nxt + dt.timedelta(hours=interval_h * 0.5 + GRACE_HOURS):
        return "overdue"
    return "ok"


def _job_reason(cfg, name: str, on: bool) -> tuple[str, str]:
    if on:
        return "on: jobs.enabled", "jobs.disabled"
    if not cfg.jobs.enabled:
        return "off: jobs.enabled is false", "jobs.enabled"
    return f"off: {name} is in jobs.disabled", "jobs.disabled"


def _step(r: Routine, cfg) -> float | None:
    """Hours from last run to next run: the fixed interval, else the config-derived one (falsy -> None)."""
    if r.every_hours:
        return r.every_hours
    try:
        return (r.interval_fn(cfg) or None) if r.interval_fn else None
    except Exception:  # noqa: BLE001
        return None


def overview(engine, now=None) -> list[dict]:
    now = _now(now)
    since = {name: _parse(v) for name, v in _stamps(engine, now)[0].items()}
    out = []
    for row in jobs.status(engine, now):
        job = jobs.REGISTRY[row["name"]]
        st = jobs.load_state(engine, job.name)
        on = row["enabled"]
        interval = job.every_hours if job.when == "every" else None
        nxt = _parse(row["next_run"])
        reason, setting = _job_reason(engine.cfg, job.name, on)
        out.append({**row, "kind": "job", "reason": reason, "setting": setting,
                    "last_error": None if st.get("last_ok", True) else st.get("last_result"),
                    "duration_s": st.get("duration_s"), "runnable": True,
                    "chip": _chip(on, st.get("last_ok"), st.get("last_run"), nxt, interval,
                                  since.get(job.name, now), now)})
    for r in ROUTINES:
        on, reason, setting = r.enabled_fn(engine.cfg)
        st = load_state(engine, r.name)
        last = _parse(st.get("last_run"))
        step = _step(r, engine.cfg)
        start = (_parse(engine.store.get(r.since_key)) or now) if r.since_key else since.get(r.name, now)
        begin = last or (start if r.since_key else None)
        nxt = begin + dt.timedelta(hours=step) if begin and step else None
        out.append({"name": r.name, "title": r.title, "kind": "routine", "schedule": r.trigger, "enabled": on,
                    "reason": reason, "setting": setting, "running": False, "last_run": st.get("last_run"),
                    "next_run": _iso(nxt) if nxt and on else None, "last_result": st.get("last_result"),
                    "last_ok": st.get("last_ok"), "last_error": st.get("last_error"),
                    "duration_s": st.get("duration_s"), "runnable": r.runnable,
                    "chip": _chip(on, st.get("last_ok"), st.get("last_run"), nxt, r.every_hours, start, now)})
    return out + deploy_jobs.rows(engine.cfg, engine.store) + remote_data_jobs.rows(engine.cfg, engine.store)


def history(engine, name: str, limit: int = 20) -> list[dict]:
    """Newest first: store events of the routine's kinds (`job` events filtered by the job name)."""
    if deploy_jobs.is_deploy(name):
        return deploy_jobs.history(engine.cfg, engine.store, name, limit)
    if remote_data_jobs.is_fetch(name):
        return remote_data_jobs.history(engine.cfg, engine.store, name, limit)
    if name in jobs.REGISTRY:
        kinds, prefix = ("job",), f"{name}:"
    elif name in BY_NAME:
        kinds, prefix = BY_NAME[name].kinds, ""
    else:
        raise ValueError(f"unknown routine {name!r}")
    if not kinds:
        return []
    marks = ",".join("?" * len(kinds))
    # substr, not LIKE: "_" in a job name would be a LIKE wildcard. substr(message, 1, 0) = '' holds for every row.
    rows = engine.store.db.execute(
        f"SELECT ts, kind, message FROM events WHERE kind IN ({marks}) AND substr(message, 1, ?) = ? "
        "ORDER BY id DESC LIMIT ?", (*kinds, len(prefix), prefix, max(1, int(limit)))).fetchall()
    return [{"ts": r[0], "kind": r[1], "message": r[2]} for r in rows]


def run(engine, name: str, running: bool | None = None) -> str:
    """Start a runnable routine by hand; anything else raises ValueError. A deploy or data fetch is only queued for the
    running koi (`running`: whether it runs; None = as `state.json` says, for the dashboard)."""
    owner = deploy_jobs if deploy_jobs.is_deploy(name) else remote_data_jobs if remote_data_jobs.is_fetch(name) else None
    if owner:
        if running is None:
            from koi.kai import inside

            running = inside.supervisor_pid() is not None
        return owner.queue(engine.cfg, engine.store, name, running)
    if name in jobs.REGISTRY:
        return jobs.run_now(engine, name)
    r = BY_NAME.get(name)
    if r is None:
        raise ValueError(f"unknown routine {name!r}")
    if not r.runnable:
        raise ValueError(f"{name} is not safe to run by hand")
    if name == "brain_upkeep":
        res = engine.brain_housekeeping(force=True)
        return "brain upkeep did not run (brain.enabled is false)" if res is None else (
            f"brain upkeep: fixed {len(res['fixed'])}, attention {len(res['attention'])}")
    if name == arch_review.NAME:
        return engine.architecture_review()
    if name == ci_results.NAME:
        engine.store.set(ci_results.ASKED_KEY, "1")
        return "queued: the running koi reads the test results on its next turn (`koi describe job ci_results`)"
    raise ValueError(f"{name} is not safe to run by hand")
