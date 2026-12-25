"""Reading an oversize brain note for a split: names of sub-notes, tags, sections, descriptions and where to cut.
Works on text and lines only, no files; `brainsplit` puts the notes together.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from koi.brain_rules import valid_name

_DESC_MAX = 100
_NAME_MAX = 40
_SEP_ROW = re.compile(r"\s*\|?[\s:|-]+")


def _nlines(text: str) -> int:
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


# --- names -----------------------------------------------------------------

def _clean(heading: str, n: int) -> str:
    h = re.sub(r"[^A-Za-z0-9 _-]", " ", heading)
    h = re.sub(r"\s+", " ", h).strip()[:_NAME_MAX].strip()
    return h or f"Part {n}"


def sub_name(parent_stem: str, heading: str, taken: Iterable[str] = (), n: int = 1) -> str:
    """File name of a sub-note: `<parent> - <heading>.md`, unique among `taken` (case-insensitive).

    `Map` parts are `Map - Index - <heading>` (never look like areas), `Brief` parts `Brief - <heading>`.
    Raises ValueError when the parent cannot have sub-notes (e.g. Log)."""
    used = {t.lower() for t in taken}
    prefixes = [{"Map": "Map - Index"}.get(parent_stem, parent_stem)]
    for root in ("Map", "Brief"):  # fallback when the parent stem is too long for a valid name
        if parent_stem.startswith(root) and root not in prefixes:
            prefixes.append(root)
    h = _clean(heading, n)
    for prefix in prefixes:
        for variant in (h, h[:20].strip() or h, h[:8].strip() or h, f"Part {n}", f"P{n}"):
            base = f"{prefix} - {variant}"
            cand, k = f"{base}.md", 1
            while cand.lower() in used:
                k += 1
                cand = f"{base} {k}.md"
            if valid_name(cand):
                return cand
    raise ValueError(f"{parent_stem}: cannot name a sub-note")


# --- split -----------------------------------------------------------------

def _tags(front: str) -> list[str]:
    m = re.search(r"^tags:\s*\[(.*?)\]\s*$", front, re.M)
    if m:
        return [t.strip().strip("'\"") for t in m.group(1).split(",") if t.strip()]
    out: list[str] = []
    in_block = False
    for ln in front.splitlines():
        if ln.startswith("tags:"):
            in_block = True
        elif in_block and ln.lstrip().startswith("- "):
            out.append(ln.lstrip()[2:].strip().strip("'\""))
        elif in_block:
            break
    return out


def _sub_front(tags: list[str], day: str) -> str:
    all_tags = list(dict.fromkeys([*tags, "split"]))
    return f"---\ntags: [{', '.join(all_tags)}]\nupdated: {day}\n---\n"


def _leading(lines: list[str]) -> list[str]:
    """Leading title/up/blank/heading lines that stay with the index of a note."""
    n = 0
    while n < len(lines) and (not lines[n].strip() or lines[n].startswith(("#", "Up: "))):
        n += 1
    return lines[:n]


def _sections(lines: list[str], marker: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    pre: list[str] = []
    secs: list[tuple[str, list[str]]] = []
    cur: list[str] | None = None
    fence = False
    for ln in lines:
        if ln.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and ln.startswith(marker):
            cur = [ln]
            secs.append((ln[len(marker):].strip(), cur))
            continue
        (cur if cur is not None else pre).append(ln)
    return pre, secs


def _desc(lines: list[str]) -> str:
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#") and not s.startswith("Up: "):
            return s[:_DESC_MAX].rstrip()
    return ""


def _table_header(content: list[str], end: int) -> list[str]:
    """Header + separator rows of the table that the cut before `end` lands in (else [])."""
    if not (0 < end < len(content) and content[end - 1].lstrip().startswith("|")
            and content[end].lstrip().startswith("|")):
        return []
    s = end - 1
    while s > 0 and content[s - 1].lstrip().startswith("|"):
        s -= 1
    if s + 1 < end and "-" in content[s + 1] and _SEP_ROW.fullmatch(content[s + 1]):
        return content[s:s + 2]
    return []


def _cut(content: list[str], cap: int) -> list[list[str]]:
    """Chunks of at most `cap` lines, cut after blank lines when possible; tables repeat their header."""
    parts: list[list[str]] = []
    prefix: list[str] = []
    i = 0
    while i < len(content):
        room = cap - len(prefix)
        if len(content) - i <= room:
            parts.append(prefix + content[i:])
            break
        cut = room
        for j in range(room - 1, room // 2 - 1, -1):
            if not content[i + j].strip():
                cut = j + 1
                break
        end = i + cut
        parts.append(prefix + content[i:end])
        prefix = _table_header(content, end)
        i = end
    return parts
