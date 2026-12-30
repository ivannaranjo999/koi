"""The project brain: a small, Obsidian-readable markdown knowledge base per project.

The coordinator copies the relevant notes into each run's `ctx/brain/` (so agents read a few
short notes instead of exploring the repository), stages the notes an agent writes to
`out/brain/` per ticket, and applies them to the brain only after the ticket merged (parallel
branches never see each other's unmerged knowledge). Pure functions, stdlib only, no AI.
The rules of a note are in `brain_rules`, the append-only notes in `brain_log`; callers import them from here.
"""

from __future__ import annotations

import datetime as dt
import glob
import re
import shutil
from pathlib import Path

from koi.brain_log import _append_lines, _archive_all, _write_atomic, record_merge
from koi.brain_rules import (
    _WIKILINK, APPEND_ONLY, DELETE_SUFFIX, TAIL_LINES, TAIL_NAME, _additions, _merge_lines, _split_frontmatter,
    area_note, valid_name, validate,
)
from koi.mdcode import without_code


def assemble(brain_dir: Path, areas: list[str] | None, dest: Path, max_bytes: int) -> list[str]:
    """Copy Brief, Map, Runtimes (when present) and the listed area maps into `dest`. Area maps stop at `max_bytes` in total."""
    if not brain_dir.is_dir():
        return []
    wanted: list[tuple[str, bool]] = [("Brief.md", False), ("Map.md", False), ("Runtimes.md", False)]
    wanted += [(area_note(str(a)), True) for a in (areas or [])]
    if brain_dir.is_dir():  # sub-notes of Brief and Map always; those of a requested area inside the cap
        wanted[3:3] = [(f.name, False) for f in sorted(brain_dir.glob("*.md"))
                       if f.name.startswith(("Brief - ", "Map - Index - "))]
        for a in (areas or []):
            prefix = f"Map - {a} - "
            wanted += [(f.name, True) for f in sorted(brain_dir.glob("*.md")) if f.name.startswith(prefix)]
    copied: list[str] = []
    total = 0
    for name, is_area in wanted:
        src = brain_dir / name
        if not valid_name(name) or name in copied or not src.is_file() or src.is_symlink():
            continue
        size = src.stat().st_size
        if is_area and total + size > max_bytes:
            break
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest / name)
        copied.append(name)
        total += size
    decisions = brain_dir / "Decisions.md"
    if decisions.is_file() and not decisions.is_symlink():
        try:
            _, body = _split_frontmatter(decisions.read_text())
            dest.mkdir(parents=True, exist_ok=True)
            (dest / TAIL_NAME).write_text("\n".join(body.splitlines()[-TAIL_LINES:]) + "\n")
        except (OSError, UnicodeDecodeError):
            pass
    return copied


def stage(out_brain: Path, pending: Path, max_lines: int,
          append_only: tuple[str, ...] | list[str] = APPEND_ONLY, brain_dir: Path | None = None,
          splits: list | None = None) -> tuple[list[str], list[str], list[str]]:
    """Copy valid notes from a run's out/brain/ to the ticket's pending dir.

    Returns (staged, problems, unstaged). An empty `<Note>.md` or a `<Note>.md.delete` marker removes
    that note from the pending dir (never from the live brain). Append-only notes are merged into an
    already staged file, so two runs of one ticket keep both sets of lines. Size is never a reason to
    reject: a whole-file note over `max_lines` is split (`brainsplit.split_note`) into an index and
    sub-notes, all staged; a line per split is appended to `splits` when it is a list.
    """
    if not out_brain.is_dir():
        return [], [], []
    unstaged: list[str] = []
    candidates: list[Path] = []
    for f in sorted(out_brain.iterdir()):
        if f.name.endswith(DELETE_SUFFIX):
            target = f.name[: -len(DELETE_SUFFIX)]
            if valid_name(target) and not f.is_symlink():
                (pending / target).unlink(missing_ok=True)
                unstaged.append(target)
            continue
        if valid_name(f.name) and f.is_file() and not f.is_symlink():
            try:
                empty = not f.read_text().strip()
            except (OSError, UnicodeDecodeError):
                empty = False
            if empty:
                (pending / f.name).unlink(missing_ok=True)
                unstaged.append(f.name)
                continue
        candidates.append(f)
    ok, problems = validate(candidates, max_lines, append_only, check_size=False)
    staged = []
    for f in ok:
        pending.mkdir(parents=True, exist_ok=True)
        if f.name in append_only:
            target = pending / f.name
            have = _additions(target.read_text()) if target.is_file() else []
            lines = have + _merge_lines(have, _additions(f.read_text()))
            target.write_text("\n".join(lines) + "\n")
        else:
            from . import brainsplit
            text = f.read_text()
            fresh = {c.name: c for c in ok}
            for old in _replaced(text, _own_subnotes(f.stem, pending), fresh):  # a re-run replaces its sub-notes
                old.unlink(missing_ok=True)
            free = {n.name for n in _replaced(text, _own_subnotes(f.stem, brain_dir), fresh)}
            taken = {n.name for n in brain_dir.glob("*.md")} - free if brain_dir and brain_dir.is_dir() else set()
            taken |= {n.name for n in pending.glob("*.md")}
            taken |= {c.name for c in ok}
            taken.discard(f.name)
            parts = brainsplit.split_note(f.name, text, max_lines, dt.date.today().isoformat(), taken=taken)
            if len(parts) > 1:
                for n, body in parts.items():
                    (pending / n).write_text(body)
                    staged.append(n)
                if isinstance(splits, list):
                    subs = [n[:-3] for n in list(parts)[1:]]
                    splits.append(f"{f.stem}: split into {len(parts)} notes ({', '.join(subs)})")
                continue
            shutil.copyfile(f, pending / f.name)
        staged.append(f.name)
    if pending.is_dir() and not any(pending.iterdir()):
        pending.rmdir()
    return staged, problems, sorted(dict.fromkeys(unstaged))


def _own_subnotes(stem: str, directory: Path | None) -> list[Path]:
    """Notes made by a split of `<stem>` in `directory`, with their own split descendants.

    A child is `<stem> - *.md` with the `split` tag and the line `Up: [[<stem>]]` (brainsplit writes
    both); a name prefix alone is not enough, since `Map - Engine - Part 1` starts with `Map - ` but
    belongs to `Map - Engine`. Children of children are followed through their own `Up:` line."""
    out: list[Path] = []
    if directory is None or not directory.is_dir():
        return out
    seen: set[str] = set()
    todo = [stem]
    while todo:
        parent = todo.pop()
        up = f"Up: [[{parent}]]"
        for n in sorted(directory.glob(f"{glob.escape(parent)} - *.md")):
            if n.name in seen or not n.is_file() or n.is_symlink() or not valid_name(n.name):
                continue
            try:
                front, body = _split_frontmatter(n.read_text())
            except (OSError, UnicodeDecodeError):
                continue
            if re.search(r"^tags:.*\bsplit\b", front, re.M) and up in (ln.strip() for ln in body.splitlines()):
                seen.add(n.name)
                out.append(n)
                todo.append(n.name[:-3])
    return out


def _replaced(text: str, subs: list[Path], fresh: dict[str, Path]) -> list[Path]:
    """The sub-notes in `subs` that an update of their parent note (new `text`) left behind.

    A sub-note stays when `text`, an updated sub-note or another staying sub-note links it: an agent that
    rewrites only the index still means the parts it names. `fresh` has the updated notes by file name."""
    old = {n.stem: n for n in subs if n.name not in fresh}
    todo = [text] + [fresh[n.name].read_text() for n in subs if n.name in fresh]
    while todo:
        for m in _WIKILINK.finditer(without_code(todo.pop())):
            linked = old.pop(m.group(1).strip(), None)
            if linked is not None:
                todo.append(linked.read_text())
    return list(old.values())


def copy_staged(pending: Path, dest: Path) -> list[str]:
    """Copy a ticket's staged notes into a later run's ctx (`dest`, created only if something is copied).
    Skips symlinks and names that are not allowed. Returns the names copied."""
    if not pending.is_dir():
        return []
    copied: list[str] = []
    for f in sorted(pending.iterdir()):
        if f.is_symlink() or not f.is_file() or not valid_name(f.name):
            continue
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dest / f.name)
        copied.append(f.name)
    return copied


def apply(pending: Path, brain_dir: Path, append_only: tuple[str, ...] | list[str] = APPEND_ONLY,
          day: str | None = None, max_lines: int | None = None, archived: list | None = None) -> list[str]:
    """Move staged notes into the brain (atomic per note) and delete the pending dir.
    Append-only notes (Decisions, Log) are appended to, never replaced."""
    day = day or dt.date.today().isoformat()
    brain_dir.mkdir(parents=True, exist_ok=True)
    applied = []
    if pending.is_dir():
        for f in sorted(pending.iterdir()):
            if f.is_file() and not f.is_symlink() and valid_name(f.name):
                if f.name in append_only:
                    live = brain_dir / f.name
                    existing = live.read_text() if live.is_file() else None
                    _write_atomic(live, _append_lines(existing, f.read_text(), f.name, day))
                else:
                    _write_atomic(brain_dir / f.name, f.read_text())
                applied.append(f.name)
        fresh = {name: brain_dir / name for name in applied}
        for name in list(applied):  # sub-notes of an earlier split that this update replaced
            if name not in append_only:
                for old in _replaced(fresh[name].read_text(), _own_subnotes(name[:-3], brain_dir), fresh):
                    old.unlink(missing_ok=True)
        shutil.rmtree(pending, ignore_errors=True)
    if max_lines is not None:
        _archive_all(brain_dir, max_lines, day, archived)
    return applied


def after_merge(brain_dir: Path, pending_root: Path, ticket_id: str, title: str,
                day: str | None = None, append_only: tuple[str, ...] | list[str] = APPEND_ONLY,
                max_lines: int | None = None, archived: list | None = None) -> list[str]:
    """Apply a merged ticket's staged notes and log the merge. Returns the applied note names."""
    day = day or dt.date.today().isoformat()
    if "/" in ticket_id or ".." in ticket_id:
        raise ValueError(f"bad ticket id {ticket_id!r}")
    applied = apply(pending_root / ticket_id, brain_dir, append_only, day)
    record_merge(brain_dir, ticket_id, title, day)
    if max_lines is not None:
        _archive_all(brain_dir, max_lines, day, archived)
    return applied


def settle(brain_dir: Path, pending_root: Path, ticket_id: str, title: str, status: str,
           day: str | None = None, append_only: tuple[str, ...] | list[str] = APPEND_ONLY,
           max_lines: int | None = None, archived: list | None = None) -> tuple[list[str], list[str]]:
    """Settle the pending notes of a ticket that finished without its own merge (split parent, dropped).
    `done`: append-only notes are appended; whole-file notes are written only if no live note of that
    name exists (a stale note never overwrites a newer one); one Log entry, once. `dropped`: discard
    the folder and change nothing. The folder is deleted. Any other status raises ValueError
    before anything is touched (a live ticket's notes are never discarded). Returns (applied, skipped) note names."""
    day = day or dt.date.today().isoformat()
    if not ticket_id or ticket_id == "." or "/" in ticket_id or "\\" in ticket_id or ".." in ticket_id:
        raise ValueError(f"bad ticket id {ticket_id!r}")
    if status not in ("done", "dropped"):
        raise ValueError(f"bad status {status!r}: only done or dropped tickets are settled")
    pending = pending_root / ticket_id
    files = []
    if pending.is_dir():
        files = [f for f in sorted(pending.iterdir())
                 if f.is_file() and not f.is_symlink() and valid_name(f.name)]
    applied: list[str] = []
    skipped: list[str] = []
    if status == "done":
        brain_dir.mkdir(parents=True, exist_ok=True)
        for f in files:
            live = brain_dir / f.name
            if f.name in append_only:
                existing = live.read_text() if live.is_file() else None
                _write_atomic(live, _append_lines(existing, f.read_text(), f.name, day))
                applied.append(f.name)
            elif live.exists():
                skipped.append(f.name)
            else:
                _write_atomic(live, f.read_text())
                applied.append(f.name)
        log = brain_dir / "Log.md"
        if not (log.is_file() and f"[[{ticket_id}]]" in log.read_text()):
            record_merge(brain_dir, ticket_id, f"{title} (done via its parts)", day)
        if max_lines is not None:
            _archive_all(brain_dir, max_lines, day, archived)
    else:  # dropped
        skipped = [f.name for f in files]
    if pending.is_dir():
        shutil.rmtree(pending, ignore_errors=True)
    return applied, skipped
