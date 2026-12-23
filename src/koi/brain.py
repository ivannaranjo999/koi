"""The project brain: a small, Obsidian-readable markdown knowledge base per project.

The coordinator copies the relevant notes into each run's `ctx/brain/` (so agents read a few
short notes instead of exploring the repository), stages the notes an agent writes to
`out/brain/` per ticket, and applies them to the brain only after the ticket merged (parallel
branches never see each other's unmerged knowledge). Pure functions, stdlib only, no AI.
"""

from __future__ import annotations

import datetime as dt
import glob
import os
import re
import shutil
import tempfile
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


def area_note(area: str) -> str:
    return f"Map - {area}.md"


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
            from . import brainsplit  # brainsplit imports this module
            text = f.read_text()
            keep = {c.name for c in ok}
            for old in _own_subnotes(f.stem, pending):  # a re-run replaces its earlier sub-notes
                if old.name not in keep:
                    old.unlink(missing_ok=True)
            live_subs = {n.name for n in _own_subnotes(f.stem, brain_dir)}
            taken = {n.name for n in brain_dir.glob("*.md")} - live_subs if brain_dir and brain_dir.is_dir() else set()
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
    for name in APPEND_ONLY:
        made = brainsplit.archive(brain_dir, name, max_lines, day)
        if archived is not None:
            archived += [f"{name[:-3]}: moved older entries to {m[:-3]}" for m in made]
    brainsplit.fix_section_links(brain_dir)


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
        for name in list(applied):  # sub-notes of an earlier split that this update replaced
            if name not in append_only:
                for old in _own_subnotes(name[:-3], brain_dir):
                    if old.name not in applied:
                        old.unlink(missing_ok=True)
        shutil.rmtree(pending, ignore_errors=True)
    if max_lines is not None:
        _archive_all(brain_dir, max_lines, day, archived)
    return applied


def _split_frontmatter(text: str) -> tuple[str, str]:
    m = _FRONTMATTER.match(text)
    return (m.group(1), text[m.end():]) if m else ("", text)


def _with_updated(front: str, day: str) -> str:
    kept = [ln for ln in front.splitlines() if not ln.startswith("updated:")]
    return "---\n" + "\n".join(kept + [f"updated: {day}"]) + "\n---\n"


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
