"""Links to notes that do not exist: did koi delete the note itself, or was it lost?

`brain.apply` deletes the sub-notes an update replaced and records their names in a hidden file of the brain folder
(`RECORD`, never copied into a run). Upkeep takes links to those notes out. Every other link without a note points
to lost knowledge: it stays and is reported (`lost`). No AI.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from koi.brain_log import _write_atomic
from koi.brain_rules import (
    _TICKET_ID, _WIKILINK, _split_frontmatter, _with_updated, broken_links, is_append_only, valid_name,
)
from koi.mdcode import edit_text

RECORD = ".removed-notes"  # one note name per line, without `.md`
_UP = re.compile(r"^\s*Up:\s*\[\[[^\[\]\n]*\]\]\s*$")
_INDEX_ENTRY = re.compile(r"^\s*[-*+]\s+\[\[([^\[\]|#\n]+)[^\[\]\n]*\]\]\s*(?:$|:|[-–—]\s)")
_BRACKETED = re.compile(r"\s*\((?:see\s+)?(\[\[[^\[\]\n]*\]\])\)")


def removed(brain_dir: Path) -> set[str]:
    """Names of the notes koi deleted itself; a note that exists again does not count."""
    try:
        names = (brain_dir / RECORD).read_text().splitlines()
    except (OSError, UnicodeDecodeError):
        return set()
    return {n for n in names if valid_name(f"{n}.md") and not (brain_dir / f"{n}.md").is_file()}


def _save(brain_dir: Path, names: set[str]) -> None:
    path = brain_dir / RECORD
    if names:
        _write_atomic(path, "".join(f"{n}\n" for n in sorted(names)))
    else:
        path.unlink(missing_ok=True)


def delete(brain_dir: Path, notes: Iterable[Path]) -> None:
    """Delete `notes` of the live brain. Recorded first: after a crash in between, `forget` corrects the record."""
    notes = list(notes)
    if notes:
        _save(brain_dir, removed(brain_dir) | {n.stem for n in notes})
        for note in notes:
            note.unlink(missing_ok=True)


def forget(brain_dir: Path) -> None:
    """Drop the records of notes that exist again, so that losing one of them later is reported."""
    if (brain_dir / RECORD).is_file():
        _save(brain_dir, removed(brain_dir))


def lost(brain_dir: Path) -> list[str]:
    """`Note: [[Target]]` for every link to a note that is gone without koi having deleted it."""
    gone = removed(brain_dir)
    return [b for b in broken_links(brain_dir) if b.split(": [[", 1)[1][:-2] not in gone]


def lost_line(link: str) -> str:
    """The one wording of a lost note, for `link` of `lost`."""
    return f"lost note: {link}"


def _unlink(line: str, nested: bool, gone: set[str]) -> str | None:
    """`line` without its links to `gone` notes; None when the line was only there for such a link."""
    targets = [m.group(1).strip() for m in _WIKILINK.finditer(line)]
    if not gone.intersection(targets):
        return line
    others = [t for t in targets if t not in gone and not _TICKET_ID.match(t)]
    entry = _INDEX_ENTRY.match(line)
    if not others and not nested and (_UP.match(line) or entry and entry.group(1).strip() in gone):
        return None

    def plain(m: re.Match[str]) -> str:
        if m.group(1).strip() not in gone:
            return m.group(0)
        alias = m.group(0)[2:-2].partition("|")[2].strip()
        return alias or m.group(1).strip()

    def bracketed(m: re.Match[str]) -> str:
        link = _WIKILINK.fullmatch(m.group(1))
        return "" if link and link.group(1).strip() in gone else m.group(0)

    return _WIKILINK.sub(plain, _BRACKETED.sub(bracketed, line))


def drop_links(brain_dir: Path, day: str) -> list[str]:
    """Take out the links to notes koi deleted itself: an index entry or `Up:` line goes, a link in a sentence
    becomes plain text. Log and Decisions are history and stay as written. One line per link."""
    forget(brain_dir)
    gone = removed(brain_dir)
    if not gone:
        return []
    changes: list[str] = []
    for broken in broken_links(brain_dir):
        stem, target = broken[:-2].split(": [[", 1)
        if target in gone and not is_append_only(stem):
            changes.append(f"{stem}: removed the link to {target}")
    for stem in dict.fromkeys(c.split(": removed the link to ", 1)[0] for c in changes):
        note = brain_dir / f"{stem}.md"
        text = edit_text(note.read_text(), lambda line, nested: _unlink(line, nested, gone))
        front, body = _split_frontmatter(text)
        _write_atomic(note, _with_updated(front, day) + body if front else text)
    return changes
