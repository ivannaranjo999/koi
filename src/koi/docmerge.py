"""Three-way merge of prose files (Markdown, reStructuredText, AsciiDoc) without AI.

Git merges by line, so two tickets that extend the same long line (a table row, a paragraph) or add a line at the
same place conflict although nothing contradicts. `merge` merges by line first and, only where that conflicts, by
word. It keeps both sides or gives up (None): two different edits of the same words are never guessed.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import PurePosixPath

from koi import textfile

DOC_SUFFIXES = {".md", ".markdown", ".rst", ".adoc"}
KEEP_MIN = 0.6  # a side that rewrote more of the text than this leaves is not merged by word
INSERT_WORDS = 3  # shorter insertions at the same spot are rival wordings, not two additions
MAX_TOKENS = 3000  # difflib is quadratic: a larger region goes to the resolver
_TOKEN = re.compile(r"\w+|\s|[^\w\s]")
_FENCE = re.compile(r"^\s*(```|~~~)")

Edit = tuple[int, int, list[str]]  # base[start:end] becomes these tokens


def is_doc(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in DOC_SUFFIXES


def is_project_doc(path: str) -> bool:
    """Whether a file only describes the project: prose in the top `docs/` folder, a README or changelog anywhere, or
    a file such as CONTRIBUTING.md at the root. Prose elsewhere may be part of the product (a page, a prompt)."""
    p = PurePosixPath(path)
    if p.name.split(".")[0].lower() in ("readme", "changelog") and (is_doc(path) or p.suffix.lower() in ("", ".txt")):
        return True
    return is_doc(path) and (p.stem.isupper() if len(p.parts) == 1 else p.parts[0].lower() in ("docs", "doc"))


def _edits(base: list[str], side: list[str]) -> list[Edit]:
    """The changes of one side. An insertion that could sit at several places is moved to the first one, so that
    both sides name the same place in the same way."""
    out: list[Edit] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, base, side, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        new = side[j1:j2]
        floor = out[-1][1] if out else 0
        while i1 == i2 and i1 > floor and base[i1 - 1] == new[-1]:
            new = [new[-1], *new[:-1]]
            i1 = i2 = i1 - 1
        out.append((i1, i2, new))
    return out


def _apply(base: list[str], edits: list[Edit], start: int, end: int) -> list[str]:
    out, pos = [], start
    for a, b, new in edits:
        out += base[pos:a] + new
        pos = b
    return out + base[pos:end]


def _groups(ours: list[Edit], theirs: list[Edit]) -> list[tuple[int, int, list[Edit], list[Edit]]]:
    """Edits of both sides that overlap or touch, together: (start, end, ours, theirs) in base order."""
    groups: list[tuple[int, int, list[Edit], list[Edit]]] = []
    for edit, side in sorted([(e, 2) for e in ours] + [(e, 3) for e in theirs], key=lambda x: (x[0][0], x[0][1])):
        if groups and edit[0] <= groups[-1][1]:
            start, end, a, b = groups.pop()
            end = max(end, edit[1])
        else:
            start, end, a, b = edit[0], edit[1], [], []
        (a if side == 2 else b).append(edit)
        groups.append((start, end, a, b))
    return groups


def _both_lines(ours: list[str], theirs: list[str], end: str = "\n") -> list[str] | None:
    """Lines added by both sides at one place: ours, then theirs. None when they share a line (the same addition
    in two versions) or cut a code block."""
    if {x.strip() for x in ours if x.strip()} & {x.strip() for x in theirs if x.strip()}:
        return None
    if any(sum(bool(_FENCE.match(x)) for x in side) % 2 for side in (ours, theirs)):
        return None
    if ours and not ours[-1].endswith(("\n", "\r")):  # the file had no newline at its end
        ours = [*ours[:-1], ours[-1] + end]
    return ours + theirs


def _both_words(ours: list[str], theirs: list[str]) -> list[str] | None:
    long_enough = all(sum(t[0].isalnum() for t in side) >= INSERT_WORDS for side in (ours, theirs))
    return ours + theirs if long_enough else None


def _merge_words(base: str, ours: str, theirs: str) -> list[str] | None:
    b, o, t = (_TOKEN.findall(x) for x in (base, ours, theirs))
    if not b or max(len(b), len(o), len(t)) > MAX_TOKENS:
        return None
    eo, et = _edits(b, o), _edits(b, t)
    if any(sum(e[1] - e[0] for e in edits) > (1 - KEEP_MIN) * len(b) for edits in (eo, et)):
        return None
    return _merge(b, eo, et, _both_words, None)


def _merge(base: list[str], ours: list[Edit], theirs: list[Edit], both, conflict) -> list[str] | None:
    out, pos = [], 0
    for start, end, a, b in _groups(ours, theirs):
        left, right = _apply(base, a, start, end), _apply(base, b, start, end)
        if not b or left == right:
            new: list[str] | None = left
        elif not a:
            new = right
        elif start == end:
            new = both(left, right)
        else:
            new = conflict(base[start:end], left, right) if conflict else None
        if new is None:
            return None
        out += base[pos:start] + new
        pos = end
    return out + base[pos:]


def merge(base: str, ours: str, theirs: str) -> str | None:
    """The text with both sides' changes, or None when they need judgement. Text inside code blocks that both
    sides changed at the same place always does."""
    b, o, t = (textfile.lines(x) for x in (base, ours, theirs))
    eo, et = _edits(b, o), _edits(b, t)
    for start, _end, a, c in _groups(eo, et):
        if a and c and a != c and sum(bool(_FENCE.match(x)) for x in b[:start]) % 2:
            return None
    end = (b[0][len(b[0].rstrip("\r\n")):] if b else "") or "\n"
    merged = _merge(b, eo, et, lambda x, y: _both_lines(x, y, end),
                    lambda x, y, z: _merge_words("".join(x), "".join(y), "".join(z)))
    return None if merged is None else "".join(merged)
