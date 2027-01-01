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

from koi import (
    filewrite, fixed_values, paths, removed_checked, removed_fallback, removed_identity, removed_models,
    removed_mounts, role_defaults, upkeep_lock, yamledit,
)

UNUSED = object()  # nothing read the key, so no value takes its place


@dataclass(frozen=True)
class Removed:
    key: str  # dotted; `*` stands for any one name (a role, a size)
    fixed: Any = UNUSED  # what koi always uses now
    carry: Callable[[Any], tuple[str, Any] | None] | None = None  # old value -> (dotted key, value) that keeps it
    words: str = ""  # says what koi does now where `fixed` alone would not
    # for a `*` key whose old default depended on the name: (that name, old value) -> what koi does now, "" for no change
    told: Callable[[str, Any], str] | None = None
    # for a whole section: (its key, old value, `quality_bias` in force) -> what each lost cell was and is now
    cells: Callable[[str, Any, str], list[str]] | None = None


def _agents_of_a_role(role: str, value: Any) -> str:
    if value == {"builder": 2, "reviewer": 2}.get(role, 1):  # the old defaults
        return ""
    if role in ("resolver", "architect"):
        return "now always 1"
    return "now only billing.max_parallel limits it"


def _turns_of_a_role(role: str, value: Any) -> str:
    turns = role_defaults.turns(role)  # also the old defaults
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
    Removed("git.release_every", fixed_values.RELEASE_EVERY),
    Removed("git.release_idle_blocked_hours", fixed_values.RELEASE_IDLE_BLOCKED_HOURS),
    Removed("git.release_max_wait_days", fixed_values.RELEASE_MAX_WAIT_DAYS),
    Removed("git.release_debounce_minutes", fixed_values.RELEASE_DEBOUNCE_MINUTES),
    Removed("git.release_ask_model", True),
    Removed("git.open_pr", True),
    Removed("git.verify_related_first", True),
    Removed("git.delete_merged_branch", True),
    Removed("git.integrate_early", True),
    Removed("git.commit_identity"),  # `_move_identity` takes it first: what it meant depends on both files
    Removed("roles.*.max_parallel", told=_agents_of_a_role),
    Removed("roles.*.max_turns", told=_turns_of_a_role),
    Removed("models.routing", cells=removed_models.routing),
    Removed("models.effort", cells=removed_models.efforts),
    Removed("models.learning", cells=removed_models.learning),
    Removed("models.default_complexity", fixed_values.DEFAULT_COMPLEXITY),
    Removed("models.escalate", True),
    Removed("models.escalate_after", fixed_values.ESCALATE_AFTER),
    Removed("billing.pace_week_full", fixed_values.PACE_WEEK_FULL),
    Removed("billing.pace_week_slow", fixed_values.PACE_WEEK_SLOW),
    Removed("billing.pace_resume_margin", fixed_values.PACE_RESUME_MARGIN),
    Removed("billing.slow_band", fixed_values.SLOW_BAND),
    Removed("billing.warn_at", fixed_values.WARN_AT),
    Removed("runner.tool_check_paid", False, words="off: koi never pays for a test prompt"),
    Removed("runner.mounts_rw"),  # in a project file `_move_mounts` takes it first; machine-wide it never counted
    Removed("fallback_stages"),  # `_move_fallback` takes it first: what changes depends on `fallback_tool`
    Removed("fallback_max_complexity", fixed_values.FALLBACK_MAX_COMPLEXITY),
)
# Keys at the top of koi.yaml.
MACHINE = (
    Removed("tick_seconds", fixed_values.TICK_SECONDS),
)


# ------------------------------------------------------------------ the data (pure)
@dataclass
class Edit:
    """One removed key: where it was, what goes with it and what to tell the person."""
    path: list[str]  # empty when only `carried` changes the file, or nothing does and `lost` is news
    emptied: list[list[str]] = field(default_factory=list)  # sections it was the only content of, innermost first
    carried: tuple[list[str], Any] | None = None  # (path, value) written instead
    identity: bool = False  # `git.commit_identity`, which needs koi.yaml and the project files to change together
    to_ro: bool = False  # `rw` mounts that must become `ro` in the file before its `rw` may count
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


def _data(raw: Any, machine: bool) -> Any:
    """The settings of a project file, or the machine-wide ones of koi.yaml."""
    return raw.get("defaults") if machine and isinstance(raw, dict) else raw


def _git(raw: Any, machine: bool) -> Any:
    data = _data(raw, machine)
    return data.get("git") if isinstance(data, dict) else None


def _move_identity(raw: Any, above: Any, machine: bool) -> tuple[Any, list[Edit]]:
    """`git.commit_identity` of one file becomes `git.co_author`."""
    at = ["defaults", "git"] if machine else ["git"]
    moved = removed_identity.move(_git(raw, machine), _git(above, True), ".".join(at) + ".")
    if moved is None:
        return raw, []
    value, lost = moved
    old = [*at, removed_identity.OLD]
    edit = Edit(old if _has(raw, old) else [], lost=lost, identity=True)
    if value is not removed_identity.KEEP:
        edit.carried = ([*at, removed_identity.NEW], value)
        raw = _with(raw, *edit.carried)
    if edit.path:
        raw, edit.emptied = _without(raw, edit.path)
    return raw, [edit]


def _move_mounts(raw: Any, above: Any, checked: bool) -> tuple[Any, list[Edit]]:
    """`runner.mounts_rw` of a project file goes, and `rw` entries it did not allow become `ro`."""
    moved = removed_mounts.move(raw, _data(above, True), checked)
    if moved is None:
        return raw, []
    value, lost = moved
    old = ["runner", removed_mounts.KEY]
    edit = Edit(old if _has(raw, old) else [], lost=lost)
    if value is not removed_mounts.KEEP:
        edit.carried, edit.to_ro = (["runner", removed_mounts.MOUNTS], value), True
        raw = _with(raw, *edit.carried)
    if edit.path:
        raw, edit.emptied = _without(raw, edit.path)
    return raw, [edit]


def _move_fallback(raw: Any, above: Any, machine: bool, checked: bool) -> tuple[Any, list[Edit]]:
    """`fallback_stages` goes, and the person hears when more stages may fall back now."""
    at = ["defaults"] if machine else []
    lost = removed_fallback.lost(_data(raw, machine), _data(above, True), first=not machine and not checked,
                                 at="defaults." if machine else "")
    old = [*at, removed_fallback.STAGES]
    edit = Edit(old if _has(raw, old) else [], lost=lost)
    if edit.path:
        raw, edit.emptied = _without(raw, edit.path)
    return raw, [edit] if edit.path or lost else []


def clean(raw: Any, *, machine: bool = False, above: Any = None, checked: bool = False) -> tuple[Any, list[Edit]]:
    """The yaml of one file without the removed keys, and what was taken out. `machine`: it is koi.yaml, not a project
    file. `above`: for a project file the yaml of koi.yaml, not cleaned. `checked`: for a project file,
    `clean_files` has been through it (`removed_checked`); without it `rw` mounts are not trusted. `raw` is never changed."""
    rows = [("", r) for r in MACHINE] + [("defaults.", r) for r in PROJECT] if machine else [("", r) for r in PROJECT]
    raw, edits = _move_identity(raw, above, machine)
    if not machine:
        # a file with any removed key is an old one, also when it came back from a copy after the step
        checked = checked and not any(True for row in PROJECT for _ in _matches(raw, row.key.split(".")))
        raw, more = _move_mounts(raw, above, checked)
        edits += more
    raw, more = _move_fallback(raw, above, machine, checked)
    edits += more
    for prefix, row in rows:
        for path in _matches(raw, (prefix + row.key).split(".")):
            value: Any = raw
            for part in path:
                value = value[part]
            edit = Edit(path)
            moved = row.carry(value) if row.carry else None
            now = row.told(path[-2], value) if row.told and value is not None else ""
            if row.cells:
                edit.lost = "; ".join(row.cells(edit.key, value, removed_models.bias_of(raw, above, machine)))
            elif moved:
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
def _carry(text: str, edit: Edit) -> str:
    try:
        return yamledit.set_value(text, *edit.carried)
    except ValueError:
        if not edit.to_ro:
            raise  # a list with entries over several lines is written anew; the copy keeps its comments
        return yamledit.set_value(yamledit.delete_key(text, edit.carried[0]), *edit.carried)


def _edited(text: str, edits: list[Edit]) -> tuple[str, list[Edit], list[Edit]]:
    """(new text, the edits done, the edits this file's layout does not allow)."""
    done, by_hand = [], []
    for edit in edits:
        try:
            new = _carry(text, edit) if edit.carried else text
            for path in filter(None, (edit.path, *edit.emptied)):
                new = yamledit.delete_key(new, path)
        except ValueError:  # UnsupportedYaml, or a value the editor cannot write
            by_hand.append(edit)
        else:
            text = new
            done.append(edit)
    return text, done, by_hand


def _above() -> Any:
    """koi.yaml as it is now, for `clean` of the project files; None when it says nothing they need (who authors
    commits, `quality_bias`, `rw` mounts, the fallback tool and the workflow it works in)."""
    try:
        text = paths.global_config().read_bytes().decode()
        needed = (removed_identity.OLD, removed_identity.NEW, "quality_bias", "rw", removed_fallback.TOOL,
                  removed_fallback.STAGES, "workflow")
        return yaml.safe_load(text) if any(word in text for word in needed) else None
    except (OSError, ValueError, yaml.YAMLError):
        return None


def _read(path: Path, machine: bool, above: Any, checked: bool) -> tuple[str, list[Edit]]:
    """The file's text (line ends kept) and its removed keys; none for a file that cannot be read, which loading reports."""
    try:
        text = path.read_bytes().decode()
        names = {row.key.rsplit(".", 1)[-1] for row in (*PROJECT, *MACHINE)} | ({removed_identity.NEW} if above else set())
        if (machine or checked) and not any(name in text for name in names):
            return text, []  # the usual case, without parsing every file at every command
        return text, clean(yaml.safe_load(text), machine=machine, above=None if machine else above,
                           checked=checked)[1]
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


def _clean_file(path: Path, machine: bool, above: Any, hold_identity: bool, checked: bool) -> tuple[list[str], bool]:
    """Take the removed keys out of one file. Returns the lines to say, and whether the file's `rw` mounts may count from
    now on (`removed_checked`). `hold_identity`: leave `git.commit_identity`, because koi.yaml still has its own and the
    two only mean the same as before together."""
    text, edits = _read(path, machine, above, checked)
    if not edits:
        return [], bool(text)  # no text: it could not be read
    held = [e for e in edits if e.identity and hold_identity]
    new, done, by_hand = _edited(text, [e for e in edits if e not in held])
    by_hand += held
    lines, written = [], True
    if done and new == text:
        lines.append(f"{path}: {'; '.join(e.lost for e in done)}")
    elif done:
        try:
            copy = _write(path, new)
        except OSError:
            by_hand, written = edits, False
        else:
            gone = [e.key for e in done if not e.lost]
            said = ([f"removed {', '.join(gone)}"] if gone else []) + [e.lost for e in done if e.lost]
            lines.append(f"{path}: settings koi no longer has: {'; '.join(said)} (copy of the old file: {copy})")
    if by_hand:
        said = [e.lost or e.key for e in by_hand]
        lines.append(f"{path}: koi ignores settings it no longer has and could not take these out, "
                     f"change them by hand: {'; '.join(said)}")
    return lines, written and not any(e.to_ro for e in by_hand)


def clean_files(events: bool = False) -> None:
    """Take the removed keys out of koi.yaml and every project file, and say so on stderr. `events`: also in the event
    log of the projects, for `koi up`, whose stderr nobody reads. Never raises: loading works without this step."""
    root = paths.projects_config_dir()
    projects = sorted(root.glob("*.yaml")) if root.is_dir() else []
    files = [(paths.global_config(), True), *((p, False) for p in projects)]
    above, checked, names = _above(), removed_checked.names(), {p.stem for p in projects}
    if checked == names and not any(_read(path, machine, above, True)[1] for path, machine in files):
        return
    try:
        with upkeep_lock.hold(removed_checked.LOCK) as mine:
            if not mine:
                return  # another koi is doing it right now
            checked = removed_checked.names()
            if checked - names:  # a deleted project: a file of that name that comes back is checked again
                checked &= names
                removed_checked.save(checked)
            above = _above()  # before koi.yaml changes: the project files are read against what it said
            for path, machine in files:
                hold = not machine and removed_identity.OLD in (_git(_above(), True) or {})
                known = path.stem in checked and not machine
                if known and _read(path, machine, above, True)[1]:  # an old file came back: not trusted until it is clean
                    checked.discard(path.stem)
                    removed_checked.save(checked)
                lines, ok = _clean_file(path, machine, above, hold, known)
                if ok and not machine and path.stem not in checked:
                    checked.add(path.stem)
                    removed_checked.save(checked)
                for line in lines:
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
