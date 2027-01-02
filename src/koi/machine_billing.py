"""`billing.reserve_for_me` and `billing.pace` are machine-wide only (T-685): the Claude usage is one pool for the whole
computer, so every project and every view judges it by the same stop line and pace. They are set in `defaults:` of
koi.yaml. A project file of an earlier version may still hold them: they are dropped before it is checked (`drop`),
`koi doctor` names them (`left_in`), and the file is never rewritten."""

from __future__ import annotations

from pathlib import Path

import yaml

from koi import paths
from koi.config_sections import BillingConfig

NAMES = ("reserve_for_me", "pace")
KEYS = tuple(f"billing.{name}" for name in NAMES)
PACES = ("even", "session", "week", "burst")


def drop(own: dict) -> dict:
    """A project's raw settings without the two keys. An empty `billing:` goes too: it must not hide `defaults:`."""
    billing = own.get("billing")
    if "billing" not in own or (billing is not None and not isinstance(billing, dict)):
        return own  # nothing to drop, or not a mapping: the loader says what is wrong with it
    kept = {k: v for k, v in (billing or {}).items() if k not in NAMES}
    out = {k: v for k, v in own.items() if k != "billing"}
    return {**out, "billing": kept} if kept else out


def left_in(project_file: Path) -> list[str]:
    """The keys a project file still holds, which count for nothing."""
    try:
        billing = (yaml.safe_load(project_file.read_text()) or {}).get("billing") or {}
        return [f"billing.{name}" for name in NAMES if name in billing]
    except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError):
        return []  # a file koi cannot read is another check's business


def stamp() -> int | None:
    """Changes when koi.yaml does."""
    try:
        return paths.global_config().stat().st_mtime_ns
    except OSError:
        return None


def read() -> BillingConfig | None:
    """The billing settings of the whole computer as koi.yaml holds them now (only `NAMES` are meant). None when it
    cannot be read or holds an unusable value, e.g. while a person is editing it."""
    from koi import config as config_mod  # local import: config.py imports this module

    try:
        raw = config_mod.load_global().defaults.get("billing") or {}
        out = BillingConfig(**{name: raw[name] for name in NAMES if name in raw})
    except Exception:  # noqa: BLE001 - whatever is wrong with the file, the caller keeps what it had
        return None
    reserve = out.reserve_for_me
    usable = out.pace in PACES and isinstance(reserve, (int, float)) and not isinstance(reserve, bool)
    return out if usable else None


def refuse_for_project(key: str, change: object = None) -> None:
    """Raise ValueError when `key` is machine-wide only: the one check of every way that could set it for a project.
    `change`: the value asked for, or `--default`."""
    if key not in KEYS:
        return
    change = "VALUE" if change is None else change
    raise ValueError(f"{key} is set for the whole computer, not per project (the Claude usage is one pool): "
                     f"run `koi set config {key} {change}` without -p")
