"""The projects whose config file `removed_settings.clean_files` has been through, or that this koi created (temporary,
like that module).

Only there `rw` in `runner.mounts` counts: an older file may hold `rw` entries that were never writable, and nothing in
the file says so. The list is next to the files; without it koi only gets stricter."""

from __future__ import annotations

from pathlib import Path

from koi import filewrite, paths, upkeep_lock

LOCK = "removed-settings"  # held while the list or the files change


def names() -> set[str]:
    try:
        return set(paths.checked_projects_file().read_text().split("\n")) - {""}
    except (OSError, ValueError):
        return set()


def covers(path: Path) -> bool:
    return path == paths.project_config(path.stem) and path.stem in names()


def add_new(project: str) -> None:
    """koi wrote this project's file just now, so it is not an old one. Skipped while another koi cleans the files: the
    next command checks the new file, which has nothing to clean."""
    try:
        with upkeep_lock.hold(LOCK) as mine:
            if mine:
                save(names() | {project})
    except OSError:
        pass  # as in `save`


def save(projects: set[str]) -> None:
    try:
        filewrite.atomic_write(paths.checked_projects_file(), "".join(f"{n}\n" for n in sorted(projects)))
    except OSError:
        pass  # the next command checks the files again; until then `rw` mounts are read-only
