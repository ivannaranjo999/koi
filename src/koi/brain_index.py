"""The generated index of the brain that agents read first: one line per area, its note and what it is for.

Pure functions over the texts of the `Map` notes; no file access, no AI. `brain.assemble` writes the result.
"""

from __future__ import annotations

import re

from koi.brain_rules import _split_frontmatter

INDEX_NAME = "Index (generated).md"  # not a valid note name, so it can never be staged
MAX_BYTES = 8000
MAX_PURPOSE = 60  # characters: a few words
MIN_PURPOSE = 8  # a shorter cut says nothing: names only
_HEAD = ["# Brain index (generated)", "One area per line; its note is `<name>.md` in this folder."]
_OTHER = "Map - Index - Other modules"
_OTHER_LINE = f"The file tables in `{_OTHER}*` are for searching with grep."
_LISTED = re.compile(r"^- \[\[(Map - [^\[\]|#]+)\]\]:\s*(.+)$", re.M)
_TICKET = re.compile(r"\s*\([^()]*\bT-\d+\b[^()]*\)|\s*(?:\[\[)?\bT-\d+\b(?:\]\])?")
_LINK = re.compile(r"\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]")
_SENTENCE_END = re.compile(r"(?<!e\.g)(?<!i\.e)\.(?:\s|$)")
_NOT_PROSE = re.compile(r"^(?:[#|>]|[-*+] |\d+\. |(?:Up|Parent|Related|Index):|(?:Part of|Back to)\b|[A-Z][A-Za-z ]{0,30}: \[\[)")


def build(notes: dict[str, str]) -> str | None:
    """The index of `notes` (file name -> text), at most MAX_BYTES; None without an area note."""
    stems = {n[:-3]: text for n, text in notes.items() if n.startswith("Map - ")}
    areas = sorted((s for s in stems if _is_area(s, stems)), key=str.lower)
    if not areas:
        return None
    head = _HEAD + ([_OTHER_LINE] if any(s.startswith(_OTHER) for s in stems) else [])
    listed = _listed(notes)
    purposes = [listed.get(a) or _first_prose(stems[a]) for a in areas]
    for cap in (*range(MAX_PURPOSE, MIN_PURPOSE - 1, -1), 0):
        lines = [_line(a, _shorten(p, cap)) for a, p in zip(areas, purposes)]
        if _size(head + lines) <= MAX_BYTES:
            return _text(head + lines)
    keep = len(lines)
    while keep and _size(head + lines[:keep] + [_more(len(lines) - keep)]) > MAX_BYTES:
        keep -= 1
    return _text(head + lines[:keep] + [_more(len(lines) - keep)])


def _is_area(stem: str, stems: dict[str, str]) -> bool:
    """False for the index notes and for a sub-note, `<area note> - <topic>`."""
    parts = stem.split(" - ")
    if parts[1] == "Index":
        return False
    return not any(" - ".join(parts[:i]) in stems for i in range(2, len(parts)))


def _listed(notes: dict[str, str]) -> dict[str, str]:
    """`- [[Map - X]]: purpose` lines of the Map notes; Map.md counts first, then the index notes."""
    found: dict[str, str] = {}
    order = sorted((n for n in notes if n.startswith("Map")),
                   key=lambda n: (n != "Map.md", not n.startswith("Map - Index"), n))
    for name in order:
        for m in _LISTED.finditer(notes[name]):
            purpose = _clean(m.group(2))
            if purpose:
                found.setdefault(m.group(1).strip(), purpose)
    return found


def _first_prose(text: str) -> str:
    fenced = False
    for line in _split_frontmatter(text)[1].splitlines():
        line = line.strip()
        if line.startswith("```"):
            fenced = not fenced
        elif line and not fenced and not _NOT_PROSE.match(line):
            purpose = _clean(line)
            if purpose:
                return purpose
    return ""


def _clean(text: str) -> str:
    """The first sentence of `text` without ticket ids and links; "" for a list or table row."""
    if text.startswith(("|", "- ")):
        return ""
    text = " ".join(_LINK.sub(r"\1", _TICKET.sub("", text)).replace("|", "/").split())
    return _SENTENCE_END.split(text, maxsplit=1)[0].rstrip(" .:;,")


def _shorten(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    if not cap:
        return ""
    cut = text[:cap]
    cut = cut.rsplit(" ", 1)[0] if " " in cut else cut[:-1]
    return cut.rstrip(" .:;,(") + "…"


def _line(area: str, purpose: str) -> str:
    return f"- {area}: {purpose}" if purpose else f"- {area}"


def _more(count: int) -> str:
    return f"{count} more: grep ctx/brain/"


def _text(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def _size(lines: list[str]) -> int:
    return len(_text(lines).encode())
