"""Settings koi no longer has: old config files that still hold them keep loading, and lose them once.

`build` refuses a key it does not know, so every removed key needs its row here, in the commit that removes it. `clean`
is the one function that takes them out. The loader calls it on every load (`koi smoke`, the dashboard and files koi
cannot write need that), and `clean_files` uses it to edit the files when a command starts.

Temporary: a later cleanup deletes this module, once every config file has been through it."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from koi import filewrite, fixed_values, paths, upkeep_lock, yamledit

UNUSED = object()  # nothing read the key, so no value takes its place


@dataclass(frozen=True)
class Removed:
    key: str  # dotted; `*` stands for any one name (a role, a size)
    fixed: Any = UNUSED  # what koi always uses now
    carry: Callable[[Any], tuple[str, Any] | None] | None = None  # old value -> (dotted key, value) that keeps it
    words: str = ""  # says what koi does now where `fixed` alone would not
    # for a `*` key whose old default depended on the name: (that name, old value) -> what koi does now, "" for no change
    told: Callable[[str, Any], str] | None = None


def _agents_of_a_role(role: str, value: Any) -> str:
    if value == {"builder": 2, "reviewer": 2}.get(role, 1):  # the old defaults
        return ""
    if role in ("resolver", "architect"):
        return "now always 1"
    return "now only billing.max_parallel limits it"


def _turns_of_a_role(role: str, value: Any) -> str:
    turns = fixed_values.ROLE_TURNS.get(role, fixed_values.OWN_ROLE_TURNS)  # also the old defaults
    if value == turns:
        return ""
    if role == "resolver":  # its cap is not learned
        return f"now always {turns}"
    return f"now koi's own {turns} turns are the floor of the learned cap (a stage's max_turns still counts)"


# Keys of a project file, and of `defaults:` in koi.yaml.
PROJECT = (
    Removed("limits.tick_seconds"),
    Removed("limits.warn_quiet_min", fixed_values.WARN_QUIET_MIN),
    Removed("limits.warn_no_change_min", fixed_values.WARN_NO_CHANGE_MIN),
    Removed("limits.max_background", fixed_values.MAX_BACKGROUND),
    Removed("limits.max_merging", fixed_values.MAX_MERGING),
    Removed("limits.remote_sync_minutes", fixed_values.REMOTE_SYNC_MINUTES),
    Removed("limits.max_attempts", fixed_values.MAX_ATTEMPTS),
    Removed("limits.max_bounces", fixed_values.MAX_BOUNCES),
    Removed("limits.max_conflict_retries", fixed_values.MAX_CONFLICT_RETRIES),
    Removed("limits.max_replans", fixed_values.MAX_REPLANS),
    Removed("limits.max_resolver_runs", fixed_values.MAX_RESOLVER_RUNS),
    Removed("limits.conflict_resolver", True),
    Removed("limits.learn_turns", True),
    # 0 was the default and meant what koi does now
    Removed("limits.max_turns_cap", 0, words=f"{fixed_values.TURN_CAP_FACTOR}x the role's built-in turns"),
    Removed("roles.*.max_parallel", told=_agents_of_a_role),
    Removed("roles.*.max_turns", told=_turns_of_a_role),
)
# Keys at the top of koi.yaml.
MACHINE = (
    Removed("tick_seconds", fixed_values.TICK_SECONDS),
)


# ------------------------------------------------------------------ the data (pure)
@dataclass
class Edit:
    """One removed key: where it was, what goes with it and what to tell the person."""
    path: list[str]
    emptied: list[list[str]] = field(default_factory=list)  # sections it was the only content of, innermost first
    carried: tuple[list[str], Any] | None = None  # (path, value) written instead
    lost: str = ""  # `limits.max_merging was 4, now always 2`; "" when nothing changes for the person

    @property
    def key(self) -> str:
        return ".".join(self.path)


def _has(data: Any, path: list[str]) -> bool:
    for part in path:
        if not isinstance(data, dict) or part not in data:
            return False
        data = data[part]
    return True


def _matches(data: Any, pattern: list[str], at: tuple[str, ...] = ()) -> Iterator[list[str]]:
    if not pattern:
        yield list(at)
    elif isinstance(data, dict):
        for name in list(data) if pattern[0] == "*" else [pattern[0]]:
            if name in data:
                yield from _matches(data[name], pattern[1:], (*at, name))


def _without(data: dict, path: list[str]) -> tuple[dict, list[list[str]]]:
    """A copy without `path` and without the sections that leaves empty, and the paths of those sections."""
    out, name = dict(data), path[0]
    if len(path) == 1:
        del out[name]
        return out, []
    child, emptied = _without(data[name], path[1:])
    if child:
        out[name] = child
    else:
        del out[name]
    return out, [[name, *p] for p in emptied] + ([] if child else [[name]])


def _with(data: Any, path: list[str], value: Any) -> Any:
    if not path:
        return value
    data = data if isinstance(data, dict) else {}
    return {**data, path[0]: _with(data.get(path[0]), path[1:], value)}


def clean(raw: Any, *, machine: bool = False) -> tuple[Any, list[Edit]]:
    """The yaml of one file without the removed keys, and what was taken out. `machine`: it is koi.yaml, not a project
    file. `raw` is never changed."""
    rows = [("", r) for r in MACHINE] + [("defaults.", r) for r in PROJECT] if machine else [("", r) for r in PROJECT]
    edits = []
    for prefix, row in rows:
        for path in _matches(raw, (prefix + row.key).split(".")):
            value: Any = raw
            for part in path:
                value = value[part]
            edit = Edit(path)
            moved = row.carry(value) if row.carry else None
            now = row.told(path[-2], value) if row.told and value is not None else ""
            if moved:
                target = (prefix + moved[0]).split(".")
                if not _has(raw, target):  # a value the person already gave the other key wins
                    edit.carried = (target, moved[1])
                    raw = _with(raw, *edit.carried)
            elif now:
                edit.lost = f"{edit.key} was {_show(value)}, {now}"
            elif row.fixed is not UNUSED and value is not None and value != row.fixed:
                edit.lost = f"{edit.key} was {_show(value)}, now always {row.words or _show(row.fixed)}"
            raw, edit.emptied = _without(raw, path)
            edits.append(edit)
    return raw, edits


def _show(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 60 else text[:59] + "…"


# ------------------------------------------------------------------ the files (once)
def _edited(text: str, edits: list[Edit]) -> tuple[str, list[Edit], list[Edit]]:
    """(new text, the edits done, the edits this file's layout does not allow)."""
    done, by_hand = [], []
    for edit in edits:
        try:
            new = yamledit.set_value(text, *edit.carried) if edit.carried else text
            for path in (edit.path, *edit.emptied):
                new = yamledit.delete_key(new, path)
        except ValueError:  # UnsupportedYaml, or a value the editor cannot write
            by_hand.append(edit)
        else:
            text = new
            done.append(edit)
    return text, done, by_hand


def _read(path: Path, machine: bool) -> tuple[str, list[Edit]]:
    """The file's text (line ends kept) and its removed keys; none for a file that cannot be read, which loading reports."""
    try:
        text = path.read_bytes().decode()
        if not any(row.key.rsplit(".", 1)[-1] in text for row in (*PROJECT, *MACHINE)):
            return text, []  # the usual case, without parsing every file at every command
        return text, clean(yaml.safe_load(text), machine=machine)[1]
    except (OSError, ValueError, yaml.YAMLError):
        return "", []


def _write(path: Path, text: str) -> Path | None:
    """Copy the file, then replace it. Returns the copy. A link stays a link: the file behind it is written."""
    target = path.resolve()
    if not os.access(target.parent, os.W_OK) or not os.access(target, os.W_OK):
        raise PermissionError(f"{path} cannot be written")  # before the copy: each one pushes out an older copy
    copy = filewrite.backup(path)
    try:
        filewrite.atomic_write(target, text)
    except OSError:
        if copy:
            copy.unlink(missing_ok=True)  # nothing changed, and the next command would leave another one
        raise
    return copy


def _clean_file(path: Path, machine: bool) -> list[str]:
    """Take the removed keys out of one file. Returns the lines to say."""
    text, edits = _read(path, machine)
    if not edits:
        return []
    new, done, by_hand = _edited(text, edits)
    lines = []
    if done:
        try:
            copy = _write(path, new)
        except OSError:
            by_hand = edits
        else:
            gone = [e.key for e in done if not e.lost]
            said = ([f"removed {', '.join(gone)}"] if gone else []) + [e.lost for e in done if e.lost]
            lines.append(f"{path}: settings koi no longer has: {'; '.join(said)} (copy of the old file: {copy})")
    if by_hand:
        said = [e.lost or e.key for e in by_hand]
        lines.append(f"{path}: koi ignores settings it no longer has and cannot edit this file, "
                     f"delete them by hand: {'; '.join(said)}")
    return lines


def clean_files(events: bool = False) -> None:
    """Take the removed keys out of koi.yaml and every project file, and say so on stderr. `events`: also in the event
    log of the projects, for `koi up`, whose stderr nobody reads. Never raises: loading works without this step."""
    root = paths.projects_config_dir()
    projects = sorted(root.glob("*.yaml")) if root.is_dir() else []
    files = [(paths.global_config(), True), *((p, False) for p in projects)]
    if not any(_read(path, machine)[1] for path, machine in files):
        return
    try:
        with upkeep_lock.hold("removed-settings") as mine:
            if not mine:
                return  # another koi is doing it right now
            for path, machine in files:
                for line in _clean_file(path, machine):
                    print(f"koi: {line}", file=sys.stderr)
                    if events:
                        _event([p.stem for p in projects] if machine else [path.stem], line)
    except OSError as e:
        print(f"koi: settings koi no longer has stay in the config files: {e}", file=sys.stderr)


def _event(projects: list[str], line: str) -> None:
    import sqlite3

    from koi.store import Store

    for name in projects:
        try:
            Store(paths.project_db(name)).event("settings_removed", line)
        except (OSError, sqlite3.Error):
            pass  # the line is on stderr
