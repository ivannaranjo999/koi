"""Watch the running agents for signs of a loop or a hang (`koi.run_warnings`) and tell the owner once (T-523).

The events of a transcript have no reliable time, so the watcher remembers when it last saw the file grow and the number
of edits rise. All of that is in one state key, so a restart of koi neither forgets nor repeats a warning."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from koi import feed, push_text, quiet_events, run_redact, run_warnings
from koi.engine_parts.common import BUILD_ROLES

LOOK_SECONDS = 30


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0  # the agent has not written anything yet


def _seconds(since: str, now: dt.datetime) -> float:
    return (now - dt.datetime.fromisoformat(since)).total_seconds()


def _look(engine, run, old: dict, now: dt.datetime) -> dict:
    """The new entry of one run; its transcript is read only when it grew."""
    path = Path(run["workdir"] or "") / "out" / "stream.jsonl"
    size, at = _size(path), now.isoformat(timespec="seconds")
    new = {"size": 0, "grown_at": run["started_at"], "edits": 0, "edited_at": run["started_at"], "seen": {},
           "warnings": [], "told": [], **old}
    if size != new["size"]:
        read = feed.read(path)
        edits = run_warnings.edits(read)
        if edits > new["edits"]:
            new["edited_at"] = at
        new.update(size=size, grown_at=at, edits=edits,
                   seen=run_warnings.from_feed(read, run_redact.cleaner(engine.cfg), run["role"]))
    limits = engine.cfg.limits
    found = [*new["seen"].get("found", []), *run_warnings.from_clock(
        new["seen"], _seconds(new["grown_at"], now), _seconds(new["edited_at"], now), run["role"] in BUILD_ROLES,
        run_warnings.Limits(limits.warn_quiet_min, limits.warn_no_change_min))]
    since = {w["code"]: w["since"] for w in new["warnings"]}
    new["warnings"] = [{**w, "since": since.get(w["code"], at)} for w in found]
    return new


def tick(engine, now: dt.datetime | None = None) -> None:
    """Look at every AI run, at most every LOOK_SECONDS."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if engine.watched_at and abs((now - engine.watched_at).total_seconds()) < LOOK_SECONDS:
        return
    engine.watched_at = now
    before, after, news = run_warnings.saved(engine.store), {}, []
    for run in engine.store.active_runs():
        if not run["handle"] or engine.is_command_role(run["role"]):  # still starting, or no AI
            continue
        key = str(run["id"])
        try:
            entry = _look(engine, run, before.get(key, {}), now)
        except Exception as e:  # noqa: BLE001 - one unreadable run must not hide the others
            failed(engine, e, run["ticket_id"])
            if key in before:
                after[key] = before[key]
            continue
        fresh = [w for w in entry["warnings"] if w["code"] not in entry["told"]]
        entry["told"] = entry["told"] + [w["code"] for w in fresh]
        after[key] = entry
        news += [(run, w["text"]) for w in fresh]
    if after != before:
        engine.store.set(run_warnings.KEY, json.dumps(after))  # before the messages: a restart must not repeat them
    for run, text in news:
        engine.notify(run_warnings.event_text(run, text), run["ticket_id"], kind="run_warning",
                      short=push_text.run_warning(run["ticket_id"], text))


def failed(engine, e: Exception, tid: str | None = None) -> None:
    """An error of the watcher goes to the event log, not again every time it looks."""
    text = f"watching the agents: {type(e).__name__}: {e}"
    quiet_events.event(engine.store, "run_watch_error", text, text, tid, slot=tid or "")
