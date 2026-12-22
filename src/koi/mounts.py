"""Real data for agents: read `runner.mounts`, refuse dangerous paths, make the per-run copies.

Pure host-side code (stdlib only, no AI). `normalize` -> `plan` -> `prepare` -> `write_listing`.
A `snapshot` (the default) is a copy made for each run, so an agent can never damage the original;
`ro` mounts the original read-only; `rw` needs `runner.mounts_rw: true` in the project. Secret paths
(`SECRET_PARTS`) are never offered, and neither is a path that contains one. See docs/data.md.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from koi import paths

MODES = ("snapshot", "ro", "rw")
SQLITE_MAGIC = b"SQLite format 3\x00"

# Parts of the home dir (and absolute paths) that hold credentials. Shared with the runner and the
# detection code: one list, so nothing else decides what is secret.
SECRET_PARTS = (
    ".ssh", ".gnupg", ".claude", ".aws", ".config/gcloud", ".azure", ".kube", ".docker",
    ".mozilla", ".config/google-chrome", ".config/chromium", "Library/Application Support/Google",
)
SECRET_ABSOLUTE = ("/var/run/docker.sock", "/run/docker.sock")


@dataclass
class Mount:
    host: Path
    mode: str = "snapshot"
    name: str = ""
    rel: str | None = None  # path inside the project repo (None = outside it)
    note: str = ""


@dataclass
class Prepared:
    source: Path  # the original on the host
    target: Path  # where the agent's copy lives (the original itself for a direct mount)
    mode: str  # mode actually used: snapshot | ro | rw
    method: str  # sqlite-backup | cp-reflink | python-copy | mount | tracked
    seconds: float = 0.0
    note: str = ""
    agent_rel: str | None = None  # copy path relative to the workdir (None = the original path)
    name: str = ""


# ------------------------------------------------------------------ parse
def _entry(raw: Any, key: str = "runner.mounts") -> tuple[str, str]:
    if isinstance(raw, str):
        path, mode = raw, "snapshot"
    elif isinstance(raw, dict):
        extra = set(raw) - {"path", "mode"}
        if extra:
            raise ValueError(f"{key}: unknown key {', '.join(sorted(map(str, extra)))} (use path and mode)")
        if "path" not in raw:
            raise ValueError(f"{key}: an entry needs a path: {raw!r}")
        path, mode = raw["path"], raw.get("mode", "snapshot")
    else:
        raise ValueError(f"{key}: an entry is a path or {{path, mode}}, got {raw!r}")
    if not isinstance(path, str) or not path.strip() or "\n" in path:
        raise ValueError(f"{key}: path must be non-empty text on one line, got {path!r}")
    if mode not in MODES:
        raise ValueError(f"{key}: unknown mode {mode!r} for {path} (one of {', '.join(MODES)})")
    return path.strip(), mode


def validate(raw: Any, key: str = "runner.mounts") -> None:
    """Raise ValueError for a malformed `runner.mounts` (None = not decided is fine)."""
    if raw is None:
        return
    if not isinstance(raw, list):
        raise ValueError(f"{key}: expected a list of paths or {{path, mode}}, got {raw!r}")
    for item in raw:
        _entry(item, key)


def normalize(raw: Any, repo: Path) -> list[Mount]:
    """Entries -> Mounts: `~` expanded, relative paths resolved against `repo`, names made unique."""
    validate(raw)
    repo = Path(repo).resolve()
    out: list[Mount] = []
    used: set[str] = set()
    for item in raw or []:
        text, mode = _entry(item)
        p = Path(text).expanduser()
        p = Path(os.path.abspath(p if p.is_absolute() else repo / p))
        try:
            rel = p.resolve().relative_to(repo).as_posix()
        except ValueError:
            rel = None
        if rel == ".":
            rel = None
        base = p.name or "data"
        name, n = base, 2
        while name in used:
            name, n = f"{base}-{n}", n + 1
        used.add(name)
        out.append(Mount(host=p, mode=mode, name=name, rel=rel))
    return out


# ------------------------------------------------------------------ secrets
def _secret_roots() -> list[tuple[Path, str]]:
    home = Path.home()
    roots = [(home / part, part) for part in SECRET_PARTS]
    roots.append((paths.config_dir(), "koi config (~/.koi/config)"))
    roots += [(Path(p), "docker socket") for p in SECRET_ABSOLUTE]
    return [(r.resolve(), why) for r, why in roots]


def is_secret(path: Path | str) -> str | None:
    """Why `path` must never be offered to an agent, or None. Also refuses a path that contains a secret."""
    p = Path(os.path.abspath(Path(path).expanduser())).resolve()
    home = Path.home().resolve()
    if p == Path(p.anchor):
        return "the whole filesystem"
    if p == home:
        return "the whole home directory"
    if "docker.sock" in p.name:
        return "a docker socket (gives root on the host)"
    if p.name == ".env" or p.name.endswith(".env") or p.name.startswith(".env."):
        return "an .env file (holds secrets)"
    for root, why in _secret_roots():
        if p == root or root in p.parents:
            return f"inside {why} (credentials)"
        if p in root.parents:
            return f"contains {why} (credentials)"
    return None


# ------------------------------------------------------------------ plan
def plan(mounts: list[Mount], cfg_runner: Any) -> tuple[list[Mount], list[tuple[Mount, str]]]:
    """(kept, dropped with reason). rw becomes ro unless runner.mounts_rw is true."""
    kept: list[Mount] = []
    dropped: list[tuple[Mount, str]] = []
    for m in mounts:
        why = is_secret(m.host)
        if why:
            dropped.append((m, f"refused: {why}"))
        elif not m.host.exists():
            dropped.append((m, "missing on this machine"))
        elif m.mode == "rw" and not getattr(cfg_runner, "mounts_rw", False):
            kept.append(Mount(m.host, "ro", m.name, m.rel,
                              "rw needs runner.mounts_rw: true for this project; mounted read-only"))
        else:
            kept.append(m)
    return kept, dropped


# ------------------------------------------------------------------ copy
def _size_capped(path: Path, cap: int) -> int:
    """Bytes under `path`, stopping as soon as the total passes `cap`."""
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
    """Copy src to dst (an existing dst is replaced); returns the method used."""
    _remove(dst)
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
                if _is_sqlite(s):
                    _sqlite_backup(s, dst / s.relative_to(src))
                    method += "+sqlite-backup"
    return method


def _git(clone: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=clone, capture_output=True, text=True, timeout=60)


def _tracked(clone: Path, rel: str) -> bool:
    return bool(_git(clone, "ls-files", "--", rel).stdout.strip())


def _exclude(clone: Path, rel: str) -> None:
    if _git(clone, "check-ignore", "-q", "--", rel).returncode == 0:
        return
    r = _git(clone, "rev-parse", "--git-path", "info/exclude")
    if r.returncode != 0:
        return
    f = Path(clone, r.stdout.strip())
    f.parent.mkdir(parents=True, exist_ok=True)
    old = f.read_text() if f.exists() else ""
    f.write_text(old + ("" if not old or old.endswith("\n") else "\n") + f"/{rel}\n")


def prepare(workdir: Path, repo_clone: Path, mounts: list[Mount], cfg_runner: Any) -> list[Prepared]:
    """Make the per-run copies (call after `plan`). Never touches the originals."""
    workdir, repo_clone = Path(workdir), Path(repo_clone)
    cap = int(getattr(cfg_runner, "mount_copy_max_mb", 500)) * 1024 * 1024
    out: list[Prepared] = []
    for m in mounts:
        if m.mode in ("ro", "rw"):
            out.append(Prepared(m.host, m.host, m.mode, "mount", 0.0, m.note, None, m.name))
            continue
        if m.rel and _tracked(repo_clone, m.rel):
            out.append(Prepared(m.host, repo_clone / m.rel, "snapshot", "tracked", 0.0,
                                "tracked by git: already in the run's clone", os.path.relpath(repo_clone / m.rel, workdir), m.name))
            continue
        target = repo_clone / m.rel if m.rel else workdir / "data" / m.name
        agent_rel = os.path.relpath(target, workdir)
        t0 = time.monotonic()
        size = _size_capped(m.host, cap)
        method, note = "", ""
        if size > cap:  # only a cheap copy-on-write is worth it for a big path
            if _cp(m.host, target, "always"):
                method, note = "cp-reflink", f"{size // 2**20} MB, copy-on-write"
            else:
                mb = size // 2**20
                out.append(Prepared(m.host, m.host, "ro", "mount", time.monotonic() - t0,
                                    f"too big to copy ({mb} MB > {cap // 2**20} MB cap), mounted read-only", None, m.name))
                continue
        else:
            method = _copy(m.host, target)
        if m.rel:
            _exclude(repo_clone, m.rel)
        out.append(Prepared(m.host, target, "snapshot", method, time.monotonic() - t0, note, agent_rel, m.name))
    return out


def write_listing(ctx_dir: Path, prepared: list[Prepared], agent_root: str,
                  dropped: list[tuple[Mount, str]] | None = None) -> Path:
    """ctx/data.md: where each path is, for the agent. Paths and modes only, never contents."""
    lines = ["# Data you may use", "",
             "original on the host | where you find it | mode | note", "--- | --- | --- | ---"]
    for p in prepared:
        seen = p.source if p.agent_rel is None else Path(agent_root) / p.agent_rel
        note = p.note or ("a copy made for this run; changes are lost" if p.mode == "snapshot" else "")
        lines.append(f"{p.source} | {seen} | {p.mode} | {note}")
    for m, why in dropped or []:
        lines.append(f"{m.host} | (not available) | {m.mode} | {why}")
    out = Path(ctx_dir) / "data.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    return out
