"""The files of a project under ~/.koi: what `koi delete project` moves away, brings back and deletes for good.

Kept data is `removed/<name>/<time>/` with `config/` (settings and `.env`), `project/` (board, brain, roles, house
rules, image file) and `state/` (history, runs). Nothing here reads or writes a project's repository."""
from __future__ import annotations

import datetime as dt
import re
import shutil
from pathlib import Path

import yaml

from koi import config as config_mod, paths

SETTINGS, DATA, HISTORY = "config", "project", "state"


class RemovalError(ValueError):
    """Why koi changes nothing, in one sentence."""


def removed_names() -> list[str]:
    """Deleted projects whose data is still kept."""
    d = paths.removed_dir()
    return sorted(p.name for p in d.iterdir() if copies(p.name)) if d.is_dir() else []


def copies(name: str) -> list[Path]:
    """The kept copies of `name`, oldest first."""
    d = paths.removed_dir() / name
    return sorted(p for p in d.iterdir() if (p / SETTINGS / f"{name}.yaml").exists()) if d.is_dir() else []


def check_name(name: str) -> None:
    """A name becomes a path below ~/.koi, so it must not lead anywhere else."""
    known = config_mod.projects()
    if "/" not in name and ".." not in name and name not in ("", ".") and (name in known or name in removed_names()):
        return
    text = f"no project {name!r}; " + (f"projects: {', '.join(known)}" if known else "koi has no project")
    if kept := removed_names():
        text += f"; deleted, data still kept: {', '.join(kept)}"
    raise RemovalError(text)


def settings_files(name: str) -> list[Path]:
    """The project's settings file, its .env file and what editors left beside them."""
    others = [p for p in config_mod.projects() if p != name and len(p) > len(name)]

    def belongs(file: str, project: str) -> bool:
        bare = file.removeprefix(".")
        return any(bare == f"{project}.{kind}" or bare.startswith((f"{project}.{kind}.", f"{project}.{kind}~"))
                   for kind in ("yaml", "env"))

    folder = paths.projects_config_dir()
    found = [p for p in folder.iterdir() if not p.is_dir() or p.is_symlink()] if folder.is_dir() else []
    return sorted(p for p in found if belongs(p.name, name) and not any(belongs(p.name, o) for o in others))


def repo_of(name: str) -> Path | None:
    """The repository the settings name, also when they no longer load."""
    try:
        return config_mod.load(name, with_secrets=False).repo
    except Exception:  # noqa: BLE001 - a broken file must not stop the deletion
        pass
    try:
        value = yaml.safe_load(paths.project_config(name).read_text())["project"]["repo"]
        return Path(str(value)).expanduser()
    except Exception:  # noqa: BLE001
        return None


def check_repo_outside(name: str, repo: Path | None) -> None:
    """Refuse when the repository lies in what would move or go."""
    if repo is None:
        return
    real = repo.resolve()
    for folder in (paths.project_dir(name), paths.project_state_dir(name), paths.removed_dir() / name):
        if real.is_relative_to(folder.resolve()):
            raise RemovalError(f"the repository {repo} lies inside {folder}, which is the project's data: move the "
                               "repository elsewhere and change `repo` first")


def linked(name: str) -> list[tuple[Path, Path]]:
    """(link, target) of the parts that are links: koi moves or deletes the link, never what it points to."""
    parts = [paths.project_dir(name), paths.project_state_dir(name), *settings_files(name)]
    return [(p, p.resolve()) for p in parts if p.is_symlink()]


def _move(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))


def new_copy(name: str, now: dt.datetime | None = None) -> Path:
    """An empty folder for the next kept copy."""
    paths.removed_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    paths.removed_dir().chmod(0o700)
    stamp = (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y%m%d-%H%M%S-%f")
    copy = paths.removed_dir() / name / stamp
    copy.mkdir(parents=True)
    return copy


def move_settings(name: str, copy: Path) -> None:
    """The first step: without its settings file koi forgets the project."""
    for p in settings_files(name):
        _move(p, copy / SETTINGS / p.name)


def put_settings_back(name: str, copy: Path) -> None:
    for p in (copy / SETTINGS).iterdir():
        _move(p, paths.projects_config_dir() / p.name)
    (copy / SETTINGS).rmdir()
    copy.rmdir()
    if not any(copy.parent.iterdir()):
        copy.parent.rmdir()


def move_data(name: str, copy: Path) -> None:
    for source, part in ((paths.project_dir(name), DATA), (paths.project_state_dir(name), HISTORY)):
        if source.exists() or source.is_symlink():
            _move(source, copy / part)


def restore(name: str) -> Path:
    """Bring the newest kept copy back; the settings file last, so koi never sees half a project."""
    if paths.project_config(name).exists():
        raise RemovalError(f"there is a project {name} already")
    found = [] if "/" in name or ".." in name else copies(name)
    if not found:
        kept = removed_names()
        raise RemovalError(f"no kept data of a project {name!r}" + (f"; kept: {', '.join(kept)}" if kept else ""))
    copy = found[-1]
    moves = [(copy / DATA, paths.project_dir(name)), (copy / HISTORY, paths.project_state_dir(name))]
    moves += [(p, paths.projects_config_dir() / p.name)
              for p in sorted((copy / SETTINGS).iterdir(), key=lambda p: p.name == f"{name}.yaml")]
    moves = [(a, b) for a, b in moves if a.exists() or a.is_symlink()]
    for _, target in moves:
        if target.is_dir() and not target.is_symlink() and not any(target.iterdir()):
            target.rmdir()
        elif target.exists() or target.is_symlink():
            raise RemovalError(f"{target} is in the way: move it elsewhere first")
    for source, target in moves:
        _move(source, target)
    shutil.rmtree(copy)
    if not any((paths.removed_dir() / name).iterdir()):
        (paths.removed_dir() / name).rmdir()
    return copy


def config_backups(name: str) -> list[Path]:
    """The copies koi made of this project's settings before it changed them."""
    d = paths.config_backups_dir()
    pattern = re.compile(rf"^\d{{8}}T\d+Z-(projects__)?{re.escape(name)}\.(yaml|env)$")
    return sorted(p for p in d.iterdir() if pattern.match(p.name)) if d.is_dir() else []


def purge_kept(name: str) -> None:
    """Delete every kept copy and what else koi holds about the settings."""
    folder = paths.removed_dir() / name
    if folder.is_symlink():
        folder.unlink()
    elif folder.is_dir():
        shutil.rmtree(folder)  # never follows a link
    for p in config_backups(name):
        p.unlink(missing_ok=True)
    checked = paths.checked_projects_file()
    if checked.is_file():
        lines = checked.read_text().splitlines()
        if name in lines:
            checked.write_text("".join(f"{line}\n" for line in lines if line != name))
