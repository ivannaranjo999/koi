"""`koi doctor` warnings about `runner.mounts`: refused, missing, writable or large paths, slow copies."""
from __future__ import annotations

import re
import statistics

from koi import mount_copy, mounts
from koi.config import Config
from koi.doctor import Check
from koi.store import Store

SLOW_SECONDS = 30
RECENT = 10


def _warn(detail: str, fix: str, name: str = "data mounts") -> Check:
    return Check(name, False, detail, fix, required=False)


def _copy_bytes(cfg: Config, m: mounts.Mount, cap: int) -> int:
    """What a snapshot would copy (for a path in the repo only what git does not track), counted up to the cap."""
    src = m.host.resolve()
    if not m.rel:
        return mount_copy._size_capped(src, cap)
    total = 0
    for rel in mount_copy.untracked(src, cfg.repo.resolve(), m.rel):
        total += mount_copy._size_capped(cfg.repo.resolve() / rel, cap)
        if total > cap:
            break
    return total


def _check_path(cfg: Config, m: mounts.Mount) -> Check | None:
    why = mounts.is_secret(m.host)
    if why:
        return _warn(f"{m.host} is refused: {why}", "remove it from runner.mounts")
    if not m.host.exists():
        return _warn(f"{m.host} is missing on this machine", "fix the path or remove it from runner.mounts")
    if m.mode == "rw" and cfg.runner.mounts_rw:
        return _warn(f"{m.host} is rw: agents can change the original", "use snapshot mode unless that is intended")
    cap = cfg.runner.mount_copy_max_mb * 1024 * 1024
    if m.mode == "snapshot" and _copy_bytes(cfg, m, cap) > cap:
        return _warn(f"{m.host} is over {cfg.runner.mount_copy_max_mb} MB: mounted read-only unless the disk "
                     "supports copy-on-write", "raise runner.mount_copy_max_mb or offer a smaller path")
    return None


def _slow_copies(cfg: Config) -> Check | None:
    seconds = []
    for row in Store(cfg.db_path).events_of_kind("mount_copy"):
        found = re.search(r" method=(\S+) seconds=([0-9.]+)", row["message"])
        if found and found[1] not in ("mount", "tracked"):  # only real copies take time
            seconds.append(float(found[2]))
        if len(seconds) == RECENT:
            break
    if not seconds or statistics.median(seconds) <= SLOW_SECONDS:
        return None
    return _warn(f"median {statistics.median(seconds):.0f}s over the last {len(seconds)} copies",
                 "offer a smaller path or use `mode: ro`", "slow data copies")


def check_mounts(cfg: Config) -> list[Check]:
    """Warnings only; nothing when no data is configured."""
    if not cfg.runner.mounts:
        return []
    out: list[Check | None] = []
    try:
        for m in mounts.normalize(cfg.runner.mounts, cfg.repo):
            try:
                out.append(_check_path(cfg, m))
            except Exception as e:  # noqa: BLE001  doctor must not crash on one path
                out.append(_warn(f"{m.host} could not be checked ({type(e).__name__})", "check the path"))
        out.append(_slow_copies(cfg))
    except Exception as e:  # noqa: BLE001
        out.append(_warn(f"could not be checked ({type(e).__name__})", "check runner.mounts"))
    return [c for c in out if c]
