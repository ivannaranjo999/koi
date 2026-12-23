"""Copying for `koi.mounts`: SQLite backup, reflink or plain copy, and what of a repo folder git lacks."""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path, PurePosixPath

SQLITE_MAGIC = b"SQLite format 3\x00"


def _size_capped(path: Path, cap: int) -> int:
    """Bytes under `path`, stopping as soon as the total passes `cap`."""
    if path.is_symlink():  # copied as a link, never followed
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                continue
            if total > cap:
                return total
    return total


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == SQLITE_MAGIC
    except OSError:
        return False


def _sqlite_backup(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    try:
        source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        source.execute("select 1 from sqlite_master limit 1")
    except sqlite3.Error:
        source = sqlite3.connect(str(src))
    try:
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()
    for suffix in ("-wal", "-shm", "-journal"):
        Path(str(dst) + suffix).unlink(missing_ok=True)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _cp(src: Path, dst: Path, reflink: str) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(["cp", "-a", f"--reflink={reflink}", str(src), str(dst)],
                           capture_output=True, timeout=3600)
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode != 0:
        _remove(dst)
    return r.returncode == 0


def _copy(src: Path, dst: Path) -> str:
    """Copy src to dst (an existing dst is replaced); returns the method used. Links are never followed."""
    _remove(dst)
    if src.is_symlink():
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(os.readlink(src))
        return "link"
    if src.is_file() and _is_sqlite(src):
        _sqlite_backup(src, dst)
        return "sqlite-backup"
    if _cp(src, dst, "auto"):
        method = "cp-reflink"
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True)
        else:
            shutil.copy2(src, dst)
        method = "python-copy"
    if dst.is_dir():  # a live database in a folder: replace its files by consistent backups
        for root, _dirs, files in os.walk(src):
            for f in files:
                s = Path(root) / f
                if not s.is_symlink() and _is_sqlite(s):
                    _sqlite_backup(s, dst / s.relative_to(src))
                    method += "+sqlite-backup"
    return method


def _keep_links_inside(src: Path, dst: Path, src_root: Path, dst_root: Path) -> int:
    """Point the links of the copy `dst` at the copy, never at the host; returns how many were removed.

    A link that leads to something under `src_root` becomes a relative link to the same place under
    `dst_root`. Any other link would reach host files that were not offered, so it is removed.
    """
    links = [dst] if dst.is_symlink() else [
        Path(root) / name for root, dirs, files in os.walk(dst) for name in dirs + files
        if os.path.islink(os.path.join(root, name))]
    real_src, real_dst = os.path.realpath(src_root), os.path.realpath(dst_root)
    removed = 0
    for link in links:
        leads_to = Path(os.path.realpath(src / link.relative_to(dst)))
        parent = link.parent
        parent.chmod(parent.stat().st_mode | 0o700)  # `cp -a` keeps a read-only folder read-only
        link.unlink()
        if leads_to.is_relative_to(real_src):
            new = os.path.join(real_dst, leads_to.relative_to(real_src))
            link.symlink_to(os.path.relpath(new, os.path.realpath(parent)))
        else:
            removed += 1
    return removed


def _git(clone: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=clone, capture_output=True, text=True, timeout=60)


def inside(clone: Path, target: Path) -> bool:
    """Is `target`'s folder really inside the clone (no symlink on the branch leads elsewhere)?"""
    root, parent = clone.resolve(), target.parent.resolve()
    return parent == root or root in parent.parents


def _sidecar(path: Path) -> bool:
    for suffix in ("-wal", "-shm", "-journal"):
        if path.name.endswith(suffix) and _is_sqlite(path.with_name(path.name[: -len(suffix)])):
            return True
    return False


def untracked(host: Path, clone: Path, rel: str) -> list[str]:
    """Repo-relative paths under `rel` that exist on the host but not in the clone's index.

    A folder with nothing tracked in it is returned whole; a file or folder that is fully tracked gives nothing.
    """
    listed = _git(clone, "--literal-pathspecs", "ls-files", "-z", "--", rel).stdout
    tracked = {t for t in listed.split("\0") if t}
    folders = {parent.as_posix() for t in tracked for parent in PurePosixPath(t).parents}
    out: list[str] = []

    def walk(path: Path, at: str) -> None:
        if at in tracked:
            return
        if at not in folders or not path.is_dir() or path.is_symlink():
            if not _sidecar(path):  # the database's own backup or the clone's copy covers it
                out.append(at)
            return
        for child in sorted(path.iterdir()):
            if child.name != ".git":
                walk(child, f"{at}/{child.name}")

    walk(host, rel)
    return out


def exclude(clone: Path, rel: str) -> None:
    if _git(clone, "check-ignore", "-q", "--", rel).returncode == 0:
        return
    r = _git(clone, "rev-parse", "--git-path", "info/exclude")
    if r.returncode != 0:
        return
    f = Path(clone, r.stdout.strip())
    f.parent.mkdir(parents=True, exist_ok=True)
    old = f.read_text() if f.exists() else ""
    pattern = re.sub(r"([*?\[\\]| $)", r"\\\1", rel)  # git reads these as wildcards
    f.write_text(old + ("" if not old or old.endswith("\n") else "\n") + f"/{pattern}\n")


def copy_pieces(pieces: list[tuple[Path, Path]], cap: int, src_root: Path,
                dst_root: Path) -> tuple[str | None, int, int]:
    """Copy each (source, destination); returns (method, bytes measured up to the cap, links removed).

    Links in the copies stay under `dst_root` (see `_keep_links_inside`).

    Over `cap` only copy-on-write is used; where that is not possible nothing is left and method is None.
    """
    size = 0
    for src, _dst in pieces:
        size += _size_capped(src, cap)
        if size > cap:
            break
    if size <= cap:
        methods = [_copy(src, dst) for src, dst in pieces]
        method = "+".join(dict.fromkeys("+".join(methods).split("+")))
        return method, size, sum(_keep_links_inside(s, d, src_root, dst_root) for s, d in pieces)
    done: list[Path] = []
    for src, dst in pieces:  # only a cheap copy-on-write is worth it for a big path
        _remove(dst)
        if not _cp(src, dst, "always"):
            for d in done:
                _remove(d)
            return None, size, 0
        done.append(dst)
    return "cp-reflink", size, sum(_keep_links_inside(s, d, src_root, dst_root) for s, d in pieces)
