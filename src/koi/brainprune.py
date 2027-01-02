"""The repository paths a map note names in its file tables and plain lists: read them, rename them, take them out.

Pure text, no git and no files: `brainmaint` decides with `brainpaths` what became of a path. Only the first cell
of a table row and a list entry made of nothing but paths are changed; prose stays as it was written.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from pathlib import PurePosixPath

from koi import mdcode

SOURCE_EXT = {".py", ".sh", ".js", ".ts", ".html", ".css", ".md"}
BACKTICK = re.compile(r"`([^`\n]+)`")
_PATHLIKE = re.compile(r"^[\w.\-]+(?:/[\w.\-]+)*/?$")
_SEP = r"(?:\s*(?:[,/;+&]|\band\b|<br ?/?>)\s*)"
_SEP_BEFORE = re.compile(_SEP + r"\Z")
_SEP_AFTER = re.compile(r"(?:\s*\([^()]*\))?" + f"({_SEP})?")  # a remark like `(tests)` belongs to the path
_LIST_ENTRY = re.compile(r"^\s*[-*+]\s+(?=`)")
_ONLY_PATHS = re.compile(rf"{BACKTICK.pattern}(?:{_SEP}{BACKTICK.pattern})*\s*")


def is_repo_path(tok: str) -> bool:
    if any(c in tok for c in "*?[]{}<>") or "://" in tok or tok.startswith(("~", "/")):
        return False
    if not _PATHLIKE.match(tok):
        return False
    return "/" in tok or PurePosixPath(tok).suffix in SOURCE_EXT | {".yaml", ".yml", ".json", ".toml"}


def named(text: str) -> list[str]:
    """Every backticked repo path in `text`."""
    return [t.strip() for t in BACKTICK.findall(text) if is_repo_path(t.strip())]


def row_paths(text: str) -> list[str]:
    """Backticked repo paths in the first cell of each markdown table row."""
    out: list[str] = []
    for line in text.splitlines():
        cells = line.strip().split("|")
        if line.strip().startswith("|") and len(cells) >= 3:
            out += named(cells[1])
    return out


def list_paths(text: str) -> list[str]:
    """Paths of the plain lists of paths: list entries that hold nothing else."""
    lines = text.split("\n")
    return [p for i, line in enumerate(lines) if (e := _list_entry(lines, i)) for p in named(e[1])
            if not mdcode.in_fence(lines, i)]


def _list_entry(lines: list[str], i: int) -> tuple[str, str] | None:
    """(bullet, paths) when line `i` is an entry of a plain list of paths with nothing nested below it."""
    m = _LIST_ENTRY.match(lines[i])
    if not m or not _ONLY_PATHS.fullmatch(lines[i][m.end():]) or mdcode.has_nested(lines, i):
        return None
    return m.group(0), lines[i][m.end():]


def _take_out(cell: str, start: int, end: int) -> str:
    """`cell` without the path at `start:end`, its remark in brackets and one separator."""
    before = _SEP_BEFORE.search(cell[:start])
    after = _SEP_AFTER.match(cell, end)
    assert after is not None  # every part of the pattern is optional
    if before:
        return cell[:before.start()] + cell[after.start(1) if after.group(1) else after.end():]
    return cell[:start] + cell[after.end():]


def _edit(cell: str, now: Mapping[str, Collection[str]]) -> str:
    """`cell` with each path of `now` replaced by its current paths; a path that has none is taken out."""
    for raw in [m.group(0) for m in BACKTICK.finditer(cell) if m.group(1).strip() in now]:
        start = cell.index(raw)
        end = start + len(raw)
        there = set(named(cell[:start] + cell[end:]))
        new = [p for p in now[raw.strip("`").strip()] if p not in there]
        cell = cell[:start] + ", ".join(f"`{p}`" for p in new) + cell[end:] if new else _take_out(cell, start, end)
    return cell


def rewrite(text: str, now: Mapping[str, Collection[str]], drop: Collection[str] = ()) -> str:
    """The note with the paths of `now` corrected: old path -> its current paths, none for a deleted file.
    A row or list entry that names nothing any more goes, and so do the lines in `drop`."""
    gone = {p: () for p, new in now.items() if not new}
    lines = text.split("\n")
    out: list[str] = []
    for i, line in enumerate(lines):
        if line.strip() in drop:
            continue
        if now.keys() & set(row_paths(line)):
            lead, cell, rest = line.split("|", 2)
            cell = _edit(cell, now)
            if not re.search(r"\w", cell):
                continue
            line = "|".join((lead, cell, rest))
        elif gone and (entry := _list_entry(lines, i)) and gone.keys() & set(named(entry[1])) \
                and not mdcode.in_fence(lines, i):
            cell = _edit(entry[1], gone)
            if not re.search(r"\w", cell):
                continue
            line = entry[0] + cell
        out.append(line)
    return "\n".join(out)
