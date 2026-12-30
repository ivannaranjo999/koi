"""Safe writes of koi's files: `atomic_write` (temp file in the same directory + os.replace, optional mode) and
`backup` (copy into state/config-backups/<UTC timestamp>-<file>, the newest 20 per file kept; .env copies are
mode 600).
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
import tempfile
from pathlib import Path

from koi import paths

KEEP_BACKUPS = 20


def atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    """Write via a temp file in the same directory and os.replace. `mode` (e.g. 0o600) is set before the
    data is written; without it an existing file keeps its mode (new files: 0o644)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _backup_name(path: Path) -> str:
    try:
        rel = path.resolve().relative_to(paths.config_dir().resolve())
        return "__".join(rel.parts)
    except ValueError:
        return path.name


def backup(path: Path) -> Path | None:
    """Copy `path` to state/config-backups/<UTC timestamp>-<name> (mode 600 for .env); keep the newest 20."""
    if not path.exists():
        return None
    d = paths.config_backups_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = _backup_name(path)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = d / f"{stamp}-{name}"
    secret = path.suffix == ".env"
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if secret else 0o644)
    try:
        with os.fdopen(fd, "wb") as f, open(path, "rb") as src:
            shutil.copyfileobj(src, f)
    except OSError:
        dest.unlink(missing_ok=True)  # half a copy (disk full) is no copy
        raise
    if secret:
        dest.chmod(0o600)
    prune_backups(name)
    return dest


def prune_backups(name: str, keep: int = KEEP_BACKUPS) -> None:
    d = paths.config_backups_dir()
    mine = sorted(p for p in d.iterdir() if p.is_file() and p.name.split("-", 1)[-1] == name)
    for old in mine[:-keep] if keep else mine:
        old.unlink()
