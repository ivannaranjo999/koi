"""Daily copies of what a person cannot get back: settings, boards and brains (the job `backup`). No AI.

One archive for all projects, `state/backups/koi-<UTC time>.tar.gz` (mode 600), the newest `backup_keep` stay. Files
with secrets are only in it with `backup_secrets`; such an archive ends in `-secrets.tar.gz`, so that kAI's container
hides it (`koi.kai.mounts`). No engine import."""
from __future__ import annotations

import datetime as dt
import io
import os
import re
import tarfile
from collections.abc import Iterator
from pathlib import Path

from koi import paths

JOB = "backup"
EVERY_HOURS = 24
FRESH_HOURS = 20  # every project has the job, one archive holds them all: the first of the day makes it
PROJECT_PARTS = ("board", "brain", "roles", "house-rules.md", "agent-image")
_STAMP = "%Y%m%dT%H%M%SZ"
_NAME = re.compile(r"^koi-(\d{8}T\d{6}Z)(-secrets)?\.tar\.gz$")


def _tree(top: Path) -> Iterator[Path]:
    """`top` itself, or the files and links below it. Links below it are listed, never followed."""
    if top.is_file():
        yield top
        return
    for root, dirs, files in os.walk(top):
        dirs.sort()
        for name in sorted([*files, *(d for d in dirs if (Path(root) / d).is_symlink())]):
            yield Path(root) / name


def _secret_files() -> list[Path]:
    return [p for folder in (paths.config_dir(), paths.projects_config_dir())
            for p in sorted(folder.glob("*.env")) if p.is_file()]


def files(secrets: bool) -> list[Path]:
    """Everything that belongs in a backup. The settings are named one by one: an unknown file there may be a secret."""
    config = [p for folder in (paths.config_dir(), paths.projects_config_dir()) for p in sorted(folder.glob("*.yaml"))]
    trees = [paths.skills_dir()]
    if paths.projects_dir().is_dir():
        trees += [d / part for d in sorted(paths.projects_dir().iterdir()) for part in PROJECT_PARTS]
    found = [p for p in [*config, paths.checked_projects_file()] if p.is_file()]
    found += [p for top in trees for p in _tree(top) if not paths.is_env_copy(p.name)]
    return found + (_secret_files() if secrets else [])


def _add(tar: tarfile.TarFile, path: Path, settings: bool) -> None:
    """Add one file under its path below KOI_HOME. A settings file that is a link (dotfiles) is stored as a file."""
    name = str(path.relative_to(paths.home()))
    if path.is_symlink() and not settings:
        tar.add(path, arcname=name, recursive=False)
    elif path.is_file():
        data = path.read_bytes()  # the size in the header must fit, also when koi writes the file right now
        info = tarfile.TarInfo(name)
        info.size, info.mtime, info.mode = len(data), int(path.stat().st_mtime), path.stat().st_mode & 0o777
        tar.addfile(info, io.BytesIO(data))


def archives() -> list[tuple[dt.datetime, Path]]:
    """(time, archive) of every backup, newest first."""
    d = paths.backups_dir()
    found = []
    for p in d.iterdir() if d.is_dir() else []:
        m = _NAME.match(p.name)
        if m and p.is_file():
            found.append((dt.datetime.strptime(m[1], _STAMP).replace(tzinfo=dt.timezone.utc), p))
    return sorted(found, reverse=True)


def create(secrets: bool, now: dt.datetime) -> tuple[Path, int]:
    """Write one archive; (path, number of files). It appears under its name only when it is complete."""
    d = paths.backups_dir()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    d.chmod(0o700)
    target = d / f"koi-{now.astimezone(dt.timezone.utc).strftime(_STAMP)}{'-secrets' if secrets else ''}.tar.gz"
    tmp = d / f".{target.name}.{os.getpid()}.tmp"
    n = 0
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as raw:
            with tarfile.open(fileobj=raw, mode="w:gz") as tar:
                for path in files(secrets):
                    try:
                        _add(tar, path, settings=paths.config_dir() in path.parents
                             and paths.skills_dir() not in path.parents)
                        n += 1
                    except FileNotFoundError:  # moved or deleted since it was listed
                        continue
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target, n


def prune(keep: int) -> int:
    old = archives()[keep:]
    for _, path in old:
        path.unlink(missing_ok=True)
    return len(old)


def job(by_hand: bool = False, now: dt.datetime | None = None) -> str:
    from koi import config, textfmt, upkeep_lock

    now = now or dt.datetime.now(dt.timezone.utc)
    gcfg = config.load_global()
    if gcfg.backup_keep == 0:
        return "off: backup_keep is 0"
    with upkeep_lock.hold(JOB) as mine:
        if not mine:
            return "another project makes the backup right now"
        newest = archives()[:1]
        if newest and not by_hand and now - newest[0][0] < dt.timedelta(hours=FRESH_HOURS):
            return f"{newest[0][1].name} is from today and holds every project"
        path, n = create(gcfg.backup_secrets, now)
        gone = prune(gcfg.backup_keep)
    text = f"{path.name}: {n} files, {textfmt.size_text(path.stat().st_size)}"
    text += ", with secrets" if gcfg.backup_secrets else ", without secrets"
    return text + (f"; {gone} old deleted" if gone else "")


def doctor_check() -> list:
    """The newest backup and where it is; never a warning (a failing job has its own)."""
    from koi import config, textfmt
    from koi.doctor import Check

    keep = config.load_global().backup_keep
    found = archives()
    if keep == 0:
        text = "off (backup_keep is 0)"
    elif not found:
        text = "none yet (made once a day while koi runs)"
    else:
        size = textfmt.size_text(sum(p.stat().st_size for _, p in found))
        text = f"{len(found)} in {paths.backups_dir()}, {size}, newest {found[0][1].name}"
    return [Check("backups", True, text, required=False)]
