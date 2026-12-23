"""Renamed settings: the old names keep working, in files and in `koi config get/set`. Pure, no AI.

An alias only moves a key in the YAML files and the settings registry. The dataclass fields in config.py keep
their old names (`cfg.git.verify_command`), so `git_section` hands the new keys back to the loader under them.
"""
from __future__ import annotations

from typing import Callable

# old key (also the dataclass field it fills) -> the key it is registered and written as
ALIASES = {"git.check_command": "commands.check", "git.verify_command": "commands.verify"}


def canonical(key: str) -> str:
    """The key a setting is registered under (`key` itself unless it is an old name)."""
    return ALIASES.get(key, key)


def old_names(key: str) -> list[str]:
    """The old names of `key`."""
    return [old for old, new in ALIASES.items() if new == key]


def old_paths(path: list[str]) -> list[list[str]]:
    """The old YAML paths of `path`; a leading `defaults` (koi.yaml) is kept."""
    prefix = path[:1] if path[:1] == ["defaults"] else []
    return [[*prefix, *old.split(".")] for old in old_names(".".join(path[len(prefix):]))]


def fold_raw(raw: dict) -> dict:
    """One config layer with old-name values copied to the new path where that is unset (the new name wins).
    Folding each layer before merging keeps a project's old name above a machine-wide new one."""
    out = dict(raw)
    for old, new in ALIASES.items():
        (old_section, old_name), (section, name) = old.split("."), new.split(".")
        source, target = out.get(old_section), out.get(section)
        if not isinstance(source, dict) or old_name not in source:
            continue
        if target is None:
            target = {}
        if isinstance(target, dict) and name not in target:
            out[section] = {**target, name: source[old_name]}
    return out


def git_section(raw: dict) -> dict | None:
    """The `git:` mapping of the merged, folded config with the new keys put back under their field names."""
    out = raw.get("git")
    for old, new in ALIASES.items():
        section, name = new.split(".")
        values = raw.get(section)
        if values is not None and not isinstance(values, dict):
            raise ValueError(f"{section} must be a mapping")
        if values and name in values:
            out = {**(out or {}), old.split(".")[1]: values[name]}
    return out


def drop_old(text: str, path: list[str], delete: Callable[[str, list[str]], str],
             prune: Callable[[str, list[str]], str]) -> str:
    """YAML `text` without the old names of `path`, so one file never holds both; emptied sections go too."""
    for old in old_paths(path):
        new = delete(text, old)
        if new != text:
            text = prune(new, old[:-1])
    return text
