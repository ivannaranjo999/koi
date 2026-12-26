"""Rules of brain notes: which names are allowed, what a valid note looks like, and how a note's text is read
(frontmatter, wikilinks, the lines of an addition). Reads files at most, never writes them; no AI.
"""

from __future__ import annotations

import re
from pathlib import Path

from koi.mdcode import without_code

FIXED_NAMES = ("Brief.md", "Map.md", "Runtimes.md", "Decisions.md", "Log.md")
_AREA = re.compile(r"^Map - ([A-Za-z0-9][A-Za-z0-9 _-]{0,149})\.md$")
_BRIEF_PART = re.compile(r"^Brief - ([A-Za-z0-9][A-Za-z0-9 _-]{0,149})\.md$")
_LOG_ARCHIVE = re.compile(r"^(Log|Decisions) (\d{4})-(\d{2})(?: part (\d{1,3}))?\.md$")
_UPDATED = re.compile(r"^updated:\s*['\"]?\d{4}-\d{2}-\d{2}['\"]?\s*$", re.M)
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\s*(?:\n|\Z)", re.S)
_LOG_ENTRY = re.compile(r"^- (\d{4})-(\d{2})-\d{2} ")
_WIKILINK = re.compile(r"\[\[([^\[\]|#\n]+)(?:[|#][^\[\]\n]*)?\]\]")
_TICKET_ID = re.compile(r"^T-\d+$")
NO_LINK_NEEDED = ("Decisions.md",)  # plus every Log*.md
APPEND_ONLY = ("Decisions.md", "Log.md")  # never replaced on apply: agents write only their new lines
TAIL_LINES = 20  # agents see the last lines of Decisions.md in ctx instead of the whole log
TAIL_NAME = "Decisions (tail).md"  # not a valid note name, so it can never be staged
DELETE_SUFFIX = ".delete"  # out/brain/<Note>.md.delete (or an empty <Note>.md) un-stages the note
SECRET_PATTERNS = (
    re.compile(r"sk-ant-"),
    re.compile(r"ghp_"),
    re.compile(r"BEGIN .*PRIVATE KEY"),
    re.compile(r"TOKEN="),
)


def valid_name(name: str) -> bool:
    """Only the known note names; never a path."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return False
    if name in FIXED_NAMES or _AREA.match(name) or _BRIEF_PART.match(name):
        return True
    m = _LOG_ARCHIVE.match(name)
    return bool(m and 1 <= int(m.group(3)) <= 12)


def is_archive(stem: str) -> bool:
    """True for a monthly archive (`Log YYYY-MM`, `Decisions YYYY-MM[ part N]`). koi fills its pages up to the line
    limit by itself, so an archive near the limit is normal and nobody has to split it."""
    return bool(_LOG_ARCHIVE.match(f"{stem}.md"))


def is_append_only(stem: str) -> bool:
    """True for Log, Decisions and their monthly archives: only koi writes and splits them."""
    return f"{stem}.md" in APPEND_ONLY or is_archive(stem)


def area_note(area: str) -> str:
    return f"Map - {area}.md"


def check_note(name: str, text: str, max_lines: int, append_only: tuple[str, ...] | list[str] = APPEND_ONLY,
               check_size: bool = True) -> str | None:
    """Why the note is not acceptable, or None. Append-only notes are additions: no frontmatter or link needed."""
    if not valid_name(name):
        return f"{name}: not an allowed note name (Brief, Brief - <Part>, Map, Map - <Area>, Decisions, Log, Log/Decisions YYYY-MM)"
    if name in append_only:
        text = _split_frontmatter(text)[1]
    lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    if check_size and lines > max_lines:
        return f"{name}: {lines} lines, over the {max_lines}-line limit; split it into smaller notes"
    fm = _FRONTMATTER.match(text)
    if name not in append_only and (not fm or not _UPDATED.search(fm.group(1))):
        return f"{name}: needs frontmatter with `updated: YYYY-MM-DD`"
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            return f"{name}: looks like it contains a secret; not stored"
    if not name.startswith(("Log", "Decisions")) and name not in NO_LINK_NEEDED and not _WIKILINK.search(text):
        return f"{name}: has no [[wikilink]]; link related notes, e.g. [[Map]] or [[Map - <Area>]]"
    return None


def size_warning(text: str, max_lines: int) -> bool:
    """True when the note is over 80% of the line limit (time to split it)."""
    lines = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    return lines > max_lines * 0.8


def broken_links(brain_dir: Path) -> list[str]:
    """`Note: [[Target]]` for every wikilink to a note that has no file. Ticket ids (T-012) and links in code
    are ignored."""
    if not brain_dir.is_dir():
        return []
    broken: list[str] = []
    for f in sorted(brain_dir.glob("*.md")):
        try:
            text = f.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        for target in dict.fromkeys(m.group(1).strip() for m in _WIKILINK.finditer(without_code(text))):
            if _TICKET_ID.match(target) or (brain_dir / f"{target}.md").is_file():
                continue
            broken.append(f"{f.stem}: [[{target}]]")
    return broken


def validate(files: list[Path], max_lines: int,
             append_only: tuple[str, ...] | list[str] = APPEND_ONLY,
             check_size: bool = True) -> tuple[list[Path], list[str]]:
    ok: list[Path] = []
    problems: list[str] = []
    for f in files:
        if f.is_symlink() or not f.is_file():
            problems.append(f"{f.name}: not a regular file")
            continue
        try:
            text = f.read_text()
        except (OSError, UnicodeDecodeError):
            problems.append(f"{f.name}: not readable as text")
            continue
        why = check_note(f.name, text, max_lines, append_only, check_size)
        if why:
            problems.append(why)
        else:
            ok.append(f)
    return ok, problems


def _additions(text: str) -> list[str]:
    """The non-blank lines of an addition (frontmatter dropped, trailing spaces kept out)."""
    return [ln.rstrip() for ln in _split_frontmatter(text)[1].splitlines() if ln.strip()]


def _merge_lines(existing: list[str], new: list[str]) -> list[str]:
    """`new` lines that are not in `existing` (compared stripped), without repeats."""
    seen = {ln.strip() for ln in existing}
    out: list[str] = []
    for ln in new:
        if ln.strip() not in seen:
            seen.add(ln.strip())
            out.append(ln)
    return out


def _split_frontmatter(text: str) -> tuple[str, str]:
    m = _FRONTMATTER.match(text)
    return (m.group(1), text[m.end():]) if m else ("", text)


def _with_updated(front: str, day: str) -> str:
    kept = [ln for ln in front.splitlines() if not ln.startswith("updated:")]
    return "---\n" + "\n".join(kept + [f"updated: {day}"]) + "\n---\n"
