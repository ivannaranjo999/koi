"""What kAI's container can see: `~/.koi` without its secrets, and every project's repo read-only.

Decides only; `container.py` turns the plan into docker arguments, `guard.py` checks the result from inside.
A file that must stay hidden gets an empty read-only file mounted over it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from koi import config as config_mod
from koi import mounts as data_mounts
from koi import paths
from koi.kai import birth

ENV_EXAMPLES = (".env.example", ".env.sample", ".env.template")  # committed on purpose, no values


@dataclass(frozen=True)
class Mount:
    host: str
    path: str
    read_only: bool = True

    def arg(self) -> str:
        return f"{self.host}:{self.path}" + (":ro" if self.read_only else "")


@dataclass
class Plan:
    mounts: list[Mount] = field(default_factory=list)
    hidden: list[Path] = field(default_factory=list)  # the files covered by the empty one
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (project, why its repo is not there)

    def identity(self) -> list[list]:
        """The hidden files themselves, not their paths: a file that is replaced, or deleted and made again, loses
        its cover, so it must count as a change. The inode number alone does not tell: ext4 gives a deleted file's
        number to the next new one. The creation time does, and an edit in place keeps it. A disk without creation
        times falls back to the change time: kAI then also restarts after an edit, but never misses a new file."""
        out = []
        for path in self.hidden:
            try:
                st = path.stat()
                out.append([str(path), st.st_dev, st.st_ino, birth.born_ns(path) or st.st_ctime_ns])
            except OSError:
                out.append([str(path), 0, 0, 0])
        return out


def _entries(folder: Path) -> list[Path]:
    """Everything in `folder` except folders. An unreadable folder raises: it cannot be called safe."""
    try:
        with os.scandir(folder) as found:
            return sorted(Path(e.path) for e in found if not e.is_dir() and os.path.exists(e.path))
    except FileNotFoundError:
        return []


def secret_files() -> list[Path]:
    """The files under KOI_HOME that hold secrets now: .env files, their backups, archives of an earlier koi."""
    out = [p for folder in (paths.config_dir(), paths.projects_config_dir(), paths.config_backups_dir())
           for p in _entries(folder) if paths.is_env_copy(p.name)]
    out += [p for p in _entries(paths.state_dir()) if p.match(paths.backup_archives_glob())]
    return out + [p for p in _entries(paths.backups_dir()) if paths.is_secret_backup(p.name)]


def repo_env_files(repo: Path) -> list[Path]:
    """`.env` and `.env.*` at the root of a repo, without the example files."""
    return [p for p in _entries(repo)
            if (p.name == ".env" or p.name.startswith(".env.")) and p.name not in ENV_EXAMPLES]


def project_repos() -> tuple[list[tuple[str, Path]], list[tuple[str, str]]]:
    """([(project, repo)], [(project, problem)]) from the project settings; reads no secret."""
    repos, problems = [], []
    for name in config_mod.projects():
        try:
            repos.append((name, Path(os.path.abspath(config_mod.load(name, with_secrets=False).repo))))
        except Exception as e:  # noqa: BLE001 - one broken project file must not stop kAI
            problems.append((name, f"its settings file does not load ({type(e).__name__})"))
    return repos, problems


def _refusal(repo: Path) -> str | None:
    if not repo.is_dir():
        return f"{repo} is missing"
    if ":" in str(repo):
        return f"{repo} has a `:` in its path, which Docker cannot mount"
    why = data_mounts.secret_place(repo)
    return f"{repo} is refused: {why}" if why else None


def plan() -> Plan:
    """Every bind mount of the container. Raises RuntimeError when a secret of KOI_HOME cannot be hidden."""
    home = os.path.abspath(paths.home())
    empty = os.path.abspath(paths.kai_empty_file())
    result = Plan()
    seen: set[str] = set()

    def add(host: str, path: str, read_only: bool = True) -> None:
        if path not in seen:  # Docker refuses the same target twice (two projects on one repo)
            seen.add(path)
            result.mounts.append(Mount(host, path, read_only))

    def hide(files: list[Path]) -> None:
        for f in files:
            if str(f) not in seen:
                result.hidden.append(f)
                add(empty, str(f))

    secrets = [Path(os.path.abspath(f)) for f in secret_files() if f.parent != paths.backups_dir()]
    bad = next((p for p in (home, *map(str, secrets)) if ":" in p), None)
    if bad:
        raise RuntimeError(f"kAI cannot start: Docker cannot mount a path with `:` ({bad})")
    add(home, home, read_only=False)
    add(empty, empty)  # over itself: the container must not fill or replace it
    hide(secrets)
    # the whole folder, not its files: koi adds archives while kAI runs
    add(os.path.abspath(paths.kai_empty_dir()), os.path.abspath(paths.backups_dir()))
    add(os.path.abspath(paths.kai_empty_dir()), os.path.abspath(paths.removed_dir()))  # deleted projects, .env files too
    repos, result.skipped = project_repos()
    for name, repo in repos:
        why = _refusal(repo)
        try:
            envs = [] if why else repo_env_files(repo)
        except OSError as e:
            envs, why = [], f"{repo} cannot be checked for .env files ({e.strerror})"
        if any(":" in f.name for f in envs):
            why = f"{repo} has an .env file with a `:` in its name, which Docker cannot hide"
        if why:
            result.skipped.append((name, why))
            continue
        add(str(repo), str(repo))
        hide(envs)
    return result
