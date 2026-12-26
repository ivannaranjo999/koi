"""Retention of run folders (`runs/<id>-<ticket>-<role>/`), the daily job `run_cleanup`. No AI.

An ended run loses `ctx/` and `home/` after CTX_DAYS, gets its transcript compressed after STREAM_DAYS (both only when
its ticket is closed) and is deleted after `runs.keep_days`. Costs and statistics are in the store and stay. The job runs
on a worker thread beside agents, so it opens its own store and board. It also keeps the package cache under its limit."""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from koi import disksize, mount_copy, package_cache, streamfile

JOB = "run_cleanup"
CTX_DAYS = 3  # prompt, brain copy and skills: only useful to look into a fresh problem
STREAM_DAYS = 7
OLD_PARTS = ("ctx", "home")
STOP_EARLY = dt.timedelta(minutes=1)  # end before the job counts as timed out
_NAME = re.compile(r"^(\d{5,})-")


@dataclass
class RunsConfig:
    keep_days: int = 90  # run folders (transcript, agent output) are deleted this many days after the run; 0 = never

    def __post_init__(self) -> None:
        if type(self.keep_days) is not int or self.keep_days < 0:  # it deletes files: never guess what was meant
            raise ValueError(f"runs.keep_days must be a whole number of days, 0 = keep forever (got {self.keep_days!r})")


def count(n: int, what: str) -> str:
    return f"{n} {what}" + ("" if n == 1 else "s")


@dataclass
class Done:
    deleted: int = 0
    trimmed: int = 0
    packed: int = 0
    freed: int = 0
    failed: list[str] = field(default_factory=list)
    stopped: bool = False  # out of time; the rest follows in the next run

    def text(self) -> str:
        from koi import textfmt

        parts = [count(n, what) + done for n, what, done in (
            (self.deleted, "old run folder", " deleted"), (self.trimmed, "prompt folder", " removed"),
            (self.packed, "transcript", " compressed")) if n]
        out = ", ".join(parts) + f"; freed {textfmt.size_text(self.freed)}" if parts else "nothing to clean up"
        if self.failed:
            out += f"; {len(self.failed)} could not be cleaned: {', '.join(self.failed[:3])}"
        return out + ("; out of time, the rest follows next time" if self.stopped else "")


def ended(runs_dir: Path, lookup: Callable[[int], Any]) -> Iterator[tuple[Path, Any]]:
    """(folder, run) of every run that is not running. Only real folders whose name is exactly that of a run
    `lookup` knows: scratch checkouts, links and folders of another store are never listed."""
    for d in sorted(runs_dir.iterdir()) if runs_dir.is_dir() else []:
        m = _NAME.match(d.name)
        if not m or d.is_symlink() or not d.is_dir():
            continue
        run = lookup(int(m.group(1)))
        if (run is None or run["status"] == "running"
                or d.name != f"{run['id']:05d}-{run['ticket_id']}-{run['role']}"):
            continue
        yield d, run


def age_days(run, now: dt.datetime) -> float:
    """Days since the run ended (since its start when the end is unknown); 0 when no time can be read."""
    try:
        end = dt.datetime.fromisoformat(run["ended_at"] or run["started_at"])
    except (TypeError, ValueError):
        return 0.0
    return (now - (end if end.tzinfo else end.replace(tzinfo=dt.timezone.utc))).total_seconds() / 86400


def delete(folder: Path) -> int:
    """Delete the whole folder of an ended run; its size. OSError when something of it is left."""
    size = disksize.tree_bytes(folder)
    mount_copy.discard([folder])
    if folder.exists():
        raise OSError("not deleted")
    return size


def clean(runs_dir: Path, runs: dict[int, Any], closed: set[str], keep_days: int, now: dt.datetime,
          deadline: dt.datetime | None = None, clock: Callable[[], dt.datetime] | None = None) -> Done:
    """Apply the retention. `closed`: ids of closed tickets; a ticket that is open, broken or missing keeps its folders
    whole until `keep_days`. One folder that fails never stops the others."""
    clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
    done = Done()
    for folder, run in ended(runs_dir, runs.get):
        if deadline and clock() >= deadline:
            done.stopped = True
            break
        age = age_days(run, now)
        try:
            if 0 < keep_days < age:
                done.freed += delete(folder)
                done.deleted += 1
            elif run["ticket_id"] in closed:
                _shrink(folder, age, done)
        except OSError:
            done.failed.append(folder.name)
    return done


def _shrink(folder: Path, age: float, done: Done) -> None:
    old = [p for name in OLD_PARTS if (p := folder / name).exists() or p.is_symlink()] if age > CTX_DAYS else []
    if old:
        size = sum(disksize.tree_bytes(p) for p in old if not p.is_symlink())
        mount_copy.discard(old)
        if any(p.exists() for p in old):
            raise OSError("not removed")
        done.trimmed += 1
        done.freed += size
    stream = folder / "out" / "stream.jsonl"
    if age > STREAM_DAYS and stream.is_file():
        size = stream.stat().st_size
        if streamfile.pack(stream):
            done.packed += 1
            done.freed += max(0, size - streamfile.packed(stream).stat().st_size)


def known(cfg) -> tuple[dict[int, Any], set[str]]:
    """(runs by id, ids of closed tickets) of a project, read with its own store and board."""
    from koi.board import CLOSED, Board
    from koi.store import Store

    closed = {t.id for t in Board.for_config(cfg).tickets() if t.status in CLOSED}
    store = Store(cfg.db_path)
    try:
        runs = {r["id"]: r for r in store.db.execute(
            "SELECT id, ticket_id, role, status, started_at, ended_at FROM runs")}
    finally:
        store.db.close()
    return runs, closed


def job(cfg, deadline: dt.datetime, now: dt.datetime | None = None) -> str:
    runs, closed = known(cfg)
    done = clean(cfg.runs_dir, runs, closed, cfg.runs.keep_days, now or dt.datetime.now(dt.timezone.utc),
                 deadline - STOP_EARLY)
    return "; ".join(t for t in (done.text(), package_cache.clean(cfg)) if t)


def doctor_check(cfg) -> list:
    """How big the runs folder is and how long koi keeps it; never a warning."""
    from koi import textfmt
    from koi.doctor import Check

    try:
        n = sum(1 for d in cfg.runs_dir.iterdir() if _NAME.match(d.name)) if cfg.runs_dir.is_dir() else 0
    except OSError:
        return []
    keep = f"deleted after {cfg.runs.keep_days} days" if cfg.runs.keep_days > 0 else "kept forever"
    size = textfmt.size_text(disksize.tree_bytes(cfg.runs_dir))
    return [Check("runs folder", True, f"{size}, {count(n, 'run')}, {keep} (runs.keep_days)", required=False)]
