"""Housekeeping of `~/.koi`, Docker and finished ticket branches, the job `home_cleanup`. No AI.

Removes stopped containers of the project and old untagged koi images, the merged branches finished tickets left
(`koi.finished_branches`), gives free space in the databases back and rotates koi.log. It waits until no agent of the project works. Every step stands alone:
one that fails is named in the result and the others still run. How long run folders stay by age is `koi.run_folders`."""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
from pathlib import Path

from koi import disksize, finished_branches, gitcore, paths, run_folders, streamfile, textfmt, upkeep_lock
from koi.runners import containers

JOB = "home_cleanup"
LOG_MAX = 10 * 1024 * 1024
LOG_KEEP = 3  # koi.log.1.gz (newest) to koi.log.3.gz
VACUUM_MIN = 1024 * 1024  # rewriting a database for less is not worth it
VACUUM_SHARE = 0.05


def vacuum(db: Path) -> int:
    """Rewrite the database without its free pages; the bytes this gave back. sqlite3.Error when it is in use."""
    if not db.is_file():
        return 0
    before = db.stat().st_size
    con = sqlite3.connect(db, timeout=5, isolation_level=None)
    try:
        page, pages, free = (con.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_size", "page_count", "freelist_count"))
        if free * page < VACUUM_MIN or free < pages * VACUUM_SHARE:
            return 0
        con.execute("VACUUM")
    finally:
        con.close()
    return max(0, before - db.stat().st_size)


def rotate_log(log: Path) -> int:
    """Move a big log to koi.log.1.gz and empty it; its size, or 0. The running koi has the file open for appending
    (`koi up -d`), so it is copied and cut, not renamed; a line written in between is lost."""
    if log.is_symlink() or not log.is_file() or log.stat().st_size <= LOG_MAX:
        return 0
    size = log.stat().st_size

    def old(n: int) -> Path:
        return log.with_name(f"{log.name}.{n}.gz")

    for n in range(LOG_KEEP, 1, -1):
        if old(n - 1).exists():
            os.replace(old(n - 1), old(n))
    streamfile.compress(log, old(1))
    os.truncate(log, 0)
    return size


def _docker(cfg) -> list[str]:
    if cfg.runner.kind != "docker":
        return []
    out = []
    gone = containers.remove_stopped(containers.owner(cfg.name))
    if gone:
        out.append(run_folders.count(len(gone), "stopped container") + " removed")
    freed = containers.prune_images()
    if freed:
        out.append(f"old agent images removed ({freed})")
    return out


def job(cfg, deadline: dt.datetime) -> str:
    done: list[str] = []
    failed: list[str] = []

    def databases(*dbs: Path) -> list[str]:
        freed = sum(vacuum(db) for db in dbs)
        return [f"databases compacted ({textfmt.size_text(freed)})"] if freed else []

    def log() -> list[str]:
        size = rotate_log(paths.log_file())
        return [f"koi.log rotated ({textfmt.size_text(size)})"] if size else []

    def step(what: str, fn) -> None:
        try:
            done.extend(fn())
        except (OSError, sqlite3.Error, ValueError, gitcore.GitError) as e:
            failed.append(f"{what} failed: {e}")

    step("Docker cleanup", lambda: _docker(cfg))
    step("cleaning up branches", lambda: finished_branches.clean(cfg, deadline))
    step("compacting koi.db", lambda: databases(cfg.db_path))
    with upkeep_lock.hold(JOB) as mine:
        if mine:  # else another project does the shared part right now
            step("compacting the shared koi.db", lambda: databases(paths.global_db()))
            step("rotating koi.log", log)
    return "; ".join(done + failed) or "nothing to clean up"


def doctor_check() -> list:
    """How big `~/.koi` is; never a warning."""
    from koi.doctor import Check

    return [Check("koi home size", True, textfmt.size_text(disksize.tree_bytes(paths.home())), required=False)]
