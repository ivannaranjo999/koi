"""Writing the append-only brain notes: add lines to Log and Decisions, log merges, move older entries into
archives. Owns the atomic write every brain note goes through; no AI.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from koi import fixed_values
from koi.brain_rules import (
    _LOG_ENTRY, _additions, _merge_lines, _split_frontmatter, _with_updated,
)


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".md")
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _append_lines(existing: str | None, additions: str, name: str, day: str) -> str:
    """The live note with `additions` added (never replaced). Lines already present are skipped.
    Log.md gets them above its first `- ` entry (newest first); other notes at the end."""
    new = _additions(additions)
    if existing is None:
        front, body = "", ("# Log\n\n" if name.startswith("Log") else "")
    else:
        front, body = _split_frontmatter(existing)
    lines = body.splitlines()
    new = _merge_lines(lines, new)
    if new:
        at = next((i for i, ln in enumerate(lines) if ln.startswith("- ")), None) if name.startswith("Log") else None
        if at is not None:
            lines[at:at] = new
        else:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += new
    return _with_updated(front, day) + "\n".join(lines).rstrip("\n") + "\n"


def _archive_all(brain_dir: Path, max_lines: int, day: str, archived: list | None) -> None:
    """Move older Log/Decisions entries into archives and repair `[[X#Heading]]` links after a split."""
    from . import brainsplit  # brainsplit imports this module
    for name in fixed_values.BRAIN_APPEND_ONLY:
        made = brainsplit.archive(brain_dir, name, max_lines, day)
        if archived is not None:
            archived += [f"{name[:-3]}: moved older entries to {m[:-3]}" for m in made]
    brainsplit.fix_section_links(brain_dir)


def roll_over(brain_dir: Path, day: str) -> list[str]:
    """Move Log.md entries from months older than its newest entry into `Log YYYY-MM.md` (appended)."""
    log = brain_dir / "Log.md"
    if not log.is_file():
        return []
    front, body = _split_frontmatter(log.read_text())
    lines = body.splitlines()
    months = [f"{m.group(1)}-{m.group(2)}" for ln in lines if (m := _LOG_ENTRY.match(ln))]
    if not months:
        return []
    newest = max(months)
    keep: list[str] = []
    moved: dict[str, list[str]] = {}
    for ln in lines:
        m = _LOG_ENTRY.match(ln)
        month = f"{m.group(1)}-{m.group(2)}" if m else None
        if month and month < newest:
            moved.setdefault(month, []).append(ln)
        else:
            keep.append(ln)
    for month, entries in sorted(moved.items()):
        archive = brain_dir / f"Log {month}.md"
        if archive.is_file():
            a_front, a_body = _split_frontmatter(archive.read_text())
            text = _with_updated(a_front, day) + a_body.rstrip("\n") + "\n" + "\n".join(entries) + "\n"
        else:
            text = _with_updated("", day) + f"# Log {month}\n\n" + "\n".join(entries) + "\n"
        _write_atomic(archive, text)
    if moved:
        _write_atomic(log, _with_updated(front, day) + "\n".join(keep).rstrip("\n") + "\n")
    return sorted(moved)


def record_merge(brain_dir: Path, ticket_id: str, title: str, day: str) -> None:
    """Prepend `- YYYY-MM-DD [[T-nnn]] title` to Log.md (newest first), then roll older months over."""
    brain_dir.mkdir(parents=True, exist_ok=True)
    log = brain_dir / "Log.md"
    front, body = _split_frontmatter(log.read_text()) if log.is_file() else ("", "# Log\n\n")
    entry = f"- {day} [[{ticket_id}]] {' '.join(title.split())}"
    _prepend_entry(brain_dir, log, front, body, entry, day)


def record_note(brain_dir: Path, text: str, day: str) -> None:
    """Prepend a plain `- YYYY-MM-DD text` line to Log.md (same mechanism as `record_merge`)."""
    brain_dir.mkdir(parents=True, exist_ok=True)
    log = brain_dir / "Log.md"
    front, body = _split_frontmatter(log.read_text()) if log.is_file() else ("", "# Log\n\n")
    _prepend_entry(brain_dir, log, front, body, f"- {day} {' '.join(text.split())}", day)


def _prepend_entry(brain_dir: Path, log: Path, front: str, body: str, entry: str, day: str) -> None:
    lines = body.splitlines()
    at = next((i for i, ln in enumerate(lines) if ln.startswith("- ")), None)
    if at is None:  # no entries yet: after the heading and blank lines
        at = len(lines)
        while at > 0 and not lines[at - 1].strip():
            at -= 1
        lines = lines[:at] + ([""] if at else []) + [entry]
    else:
        lines.insert(at, entry)
    _write_atomic(log, _with_updated(front, day) + "\n".join(lines).rstrip("\n") + "\n")
    roll_over(brain_dir, day)
