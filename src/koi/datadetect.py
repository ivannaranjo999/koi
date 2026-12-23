"""Find the databases and data folders a project uses, for `koi init` to propose as `runner.mounts`.

Stdlib only, no AI. Looks at (1) untracked and ignored files and (2) path strings in tracked code and
config files. `.env*` files are never read, `mounts.is_secret` decides what is secret, and file
contents never appear in the result (only "file:line"). `run` is injectable, like in `koi.detect`.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Iterator

from koi import mounts, paths

MAX_UNTRACKED = 2000
MAX_FILES = 300
MAX_BYTES = 200 * 1024
MAX_SIZED = 20_000  # files counted when sizing a folder

DB_SUFFIXES = (".db", ".sqlite", ".sqlite3")
DATA_DIRS = {"data", "var", "instance", "storage", "uploads", "media"}
NOISE_DIRS = (".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".tox", ".pytest_cache",
              "site-packages", "vendor", "target", "dist", "build")
CONFIG_PATTERNS = ("*.py", "*.js", "*.ts", "*.toml", "*.yaml", "*.yml", "*.json", "*.ini")
SYSTEM_ROOTS = ("/bin", "/sbin", "/lib", "/lib64", "/usr", "/etc", "/dev", "/proc", "/sys", "/run",
                "/boot", "/var/run")

# Lower is a better source.
URL, VOLUME, DB_FILE, FOLDER, ABSOLUTE = range(5)

_SQLITE_URL = re.compile(r"sqlite(?:\+\w+)?:///([^\s\"'?#`,)]+)")
_FILE_URL = re.compile(r"(?<![\w-])file:(?://(?=/))?([^\s\"'?#`,:)]+\.(?:db|sqlite3?))(?![\w.])")
_VOLUME = re.compile(r"^\s*-\s*[\"']?((?:\.{1,2}|~)?/[^\"':\s]*|\.{1,2}):/")
_SOURCE = re.compile(r"^\s*(?:-\s*)?source:\s*[\"']?((?:\.{1,2}|~)?/[^\"':\s]*)")
_ABSOLUTE = re.compile(r"(?<![\w.:/~$}\\<-])(/[\w.-]+(?:/[\w.-]+)+)")


@dataclass
class Candidate:
    path: str  # relative to the repo when inside it, else absolute
    kind: str  # sqlite | folder | config (another file a config names)
    size: int  # bytes
    source: str  # "file:line" or why git listed it


@dataclass
class _Found:
    path: Path
    rank: int
    source: str


def _git_list(repo: Path, run, *args: str) -> list[str]:
    try:
        r = run(["git", "ls-files", "-z", *args], cwd=repo, capture_output=True, text=True,
                errors="surrogateescape", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    return [x for x in (r.stdout or "").split("\0") if x] if r.returncode == 0 else []


def _untracked(repo: Path, run, rel: str = ".") -> list[str]:
    """Untracked files, ignored ones included, without dependency and build folders."""
    skip = [f":(exclude,glob)**/{d}/**" for d in NOISE_DIRS]
    return _git_list(repo, run, "--others", "--", f":(literal){rel}" if rel != "." else rel, *skip)


def _is_env(name: str) -> bool:
    return name.startswith(".env") or name.endswith(".env")


def _from_untracked(repo: Path, run) -> Iterator[_Found]:
    ignored = _git_list(repo, run, "--others", "--ignored", "--exclude-standard", "--", ".",
                        *[f":(exclude,glob)**/{d}/**" for d in NOISE_DIRS])
    listed = dict.fromkeys(ignored + _untracked(repo, run))  # ignored first, so the cap keeps them
    for rel in list(listed)[:MAX_UNTRACKED]:
        parts = Path(rel).parts
        for i, part in enumerate(parts[:-1]):
            if part in DATA_DIRS:
                yield _Found(repo.joinpath(*parts[:i + 1]), FOLDER, f"untracked folder `{part}`")
                break
        if rel.endswith(DB_SUFFIXES):
            yield _Found(repo / rel, DB_FILE, "untracked SQLite file")


def _config_files(repo: Path, run) -> list[str]:
    names = [f for f in _git_list(repo, run)
             if any(fnmatch(Path(f).name, p) for p in CONFIG_PATTERNS)
             and not any(_is_env(part) or part in NOISE_DIRS for part in Path(f).parts)]
    names.sort(key=lambda f: (not Path(f).name.startswith("docker-compose"), len(Path(f).parts), f))
    return names[:MAX_FILES]


def _read(path: Path, repo: Path) -> str:
    """The text of a tracked config file; '' for links that could lead to a secret, or big files."""
    try:
        real = path.resolve()
        if path.is_symlink() or repo not in real.parents or not real.is_file() or real.stat().st_size > MAX_BYTES:
            return ""
        return real.read_text(errors="replace")
    except OSError:
        return ""


def _resolve(text: str, *bases: Path) -> Path | None:
    """The first existing path `text` names (relative ones are tried against each base)."""
    try:
        p = Path(text).expanduser()
        for q in [p] if p.is_absolute() else [b / p for b in bases]:
            if q.exists():
                return Path(os.path.abspath(q))
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _from_configs(repo: Path, run) -> Iterator[_Found]:
    for rel in _config_files(repo, run):
        here = (repo / rel).parent
        compose = fnmatch(Path(rel).name, "docker-compose*.y*ml")
        for n, line in enumerate(_read(repo / rel, repo).splitlines(), 1):
            hits = [(m, URL, (repo, here)) for m in _SQLITE_URL.findall(line)]
            hits += [(m, URL, (here, repo)) for m in _FILE_URL.findall(line)]
            if compose:
                hits += [(m, VOLUME, (here,)) for rx in (_VOLUME, _SOURCE) for m in rx.findall(line)]
            hits += [(m, ABSOLUTE, ()) for m in _ABSOLUTE.findall(line)]
            for text, rank, bases in hits:
                path = _resolve(text, *bases)
                if path:
                    yield _Found(path, rank, f"{rel}:{n}")


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _allowed(found: _Found, repo: Path, run) -> str | None:
    """The path to propose for `found`, or None when it must not be offered."""
    path = found.path
    real = path.resolve()
    if not str(path).isprintable() or not (real.is_file() or real.is_dir()):
        return None
    if _under(repo, real):  # the repo itself or a folder above it
        return None
    if _under(real, repo):
        rel = real.relative_to(repo).as_posix()
        if any(part in NOISE_DIRS for part in Path(rel).parts) or not _untracked(repo, run, rel):
            return None  # dependencies, or all tracked: already in the run's clone
        out = f"./{rel}" if rel.startswith("~") else rel
    else:
        if len(real.parts) < 3 or _under(real, paths.home().resolve()):
            return None  # `/tmp`, `/home`, ... and koi's own data
        if any(_under(p, Path(r)) for p in (real, path) for r in SYSTEM_ROOTS):
            return None
        out = str(path)
    return None if mounts.is_secret(path) else out


def _is_sqlite(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = count = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
            count += 1
        if count >= MAX_SIZED:
            break
    return total


def detect(repo: Path, run=subprocess.run) -> list[Candidate]:
    """What the project at `repo` seems to use, best source first, no path inside another."""
    repo = Path(repo).resolve()
    found = [*_from_configs(repo, run), *_from_untracked(repo, run)]
    found.sort(key=lambda f: f.rank)
    seen: set[Path] = set()
    kept: list[tuple[Path, Candidate]] = []
    for f in found:
        try:
            real = f.path.resolve()
            if real in seen:
                continue
            seen.add(real)
            if f.rank == DB_FILE and (mounts.is_secret(f.path) or not _is_sqlite(real)):
                continue
            out = _allowed(f, repo, run)
            if out is None:
                continue
            kind = "folder" if real.is_dir() else "sqlite" if _is_sqlite(real) else "config"
            kept.append((real, Candidate(out, kind, size_of(real), f.source)))
        except (OSError, RuntimeError):
            continue
    folders = {real for real, c in kept if c.kind == "folder"}
    return [c for real, c in kept if not folders.intersection(real.parents)]
