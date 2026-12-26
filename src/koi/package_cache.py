"""The downloads of pip and npm that agent runs of one project share (T-154). Every run starts with an empty HOME, so
without this folder each one downloaded the same packages again.

One folder per project, never shared between projects. koi's own full check does not use it (it has its own,
`runners.docker._cache_args`), so nothing an agent leaves here reaches the check that guards a merge."""
from __future__ import annotations

import os
from pathlib import Path

from koi import mount_copy, paths

ENV = {"PIP_CACHE_DIR": "pip", "npm_config_cache": "npm"}  # variable -> folder in the cache


def env(root: str) -> dict[str, str]:
    """The variables that point pip and npm to the cache at `root` (as the agent sees it)."""
    return {name: f"{root}/{folder}" for name, folder in ENV.items()}


def for_run(cfg) -> str | None:
    """The project's cache folder, created when missing; None when it is turned off or cannot be made."""
    if not cfg.runner.package_cache_gb:
        return None
    root = paths.package_cache_dir(cfg.name)
    try:
        for folder in ENV.values():  # made here, so Docker does not make them as root
            (root / folder).mkdir(parents=True, exist_ok=True)
    except OSError:  # a cache never stops a run
        return None
    return str(root)


def _units(root: Path) -> list[tuple[float, int, Path]]:
    """(last use, size, path) of what can be deleted on its own: a file, or a whole package folder of npx."""
    npx = root / ENV["npm_config_cache"] / "_npx"
    found: dict[Path, tuple[float, int]] = {}
    for folder, _, names in os.walk(root):
        for name in names:
            path = Path(folder, name)
            try:
                st = path.lstat()
            except OSError:  # a running agent just replaced it
                continue
            unit = npx / path.relative_to(npx).parts[0] if npx in path.parents else path
            used, size = found.get(unit, (0.0, 0))
            found[unit] = (max(used, st.st_atime, st.st_mtime), size + st.st_size)
    return sorted((used, size, path) for path, (used, size) in found.items())


def trim(root: Path, limit: int) -> int:
    """Delete what was not used for longest until at most `limit` bytes are left; returns the bytes freed. Safe beside
    a running agent: pip and npm download a missing file again."""
    units = _units(root) if root.is_dir() else []
    over, freed = sum(size for _, size, _ in units) - limit, 0
    for _, size, path in units:
        if freed >= over:
            break
        if path.is_dir() and not path.is_symlink():
            mount_copy.discard([path])
        else:
            path.unlink(missing_ok=True)
        freed += size
    return freed


def clean(cfg) -> str:
    """Keep the project's cache under `runner.package_cache_gb` (0 empties it); what was done, "" for nothing."""
    from koi import textfmt

    try:
        freed = trim(paths.package_cache_dir(cfg.name), int(cfg.runner.package_cache_gb * 1024**3))
    except OSError as e:
        return f"package cache not cleaned: {e}"
    return f"package cache: freed {textfmt.size_text(freed)}" if freed else ""
