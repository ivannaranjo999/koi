"""Brain maintenance without AI: check the notes against the repo and apply the safe fixes.

Pure stdlib. `check` reports; `fix` corrects the paths of moved files in the first column of file tables and takes
out deleted ones (`brainpaths` asks git, `brainprune` edits the text), removes links to notes koi deleted itself
(`brainlinks`), appends rows for unlisted files to an `## Unlisted files` section and takes those rows out again
once they are not needed (prose is never deleted or rewritten);
`attention` and `write_attention` turn what is left into a file for a human.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from . import brain, brain_rules, brainlinks, brainpaths, brainprune
from .brainprune import SOURCE_EXT, row_paths

SECTION = "## Unlisted files"
PLACEHOLDER = "(new file, describe me)"
_SOURCE_DIRS = ("src/", "scripts/")  # tracked files here count as source; tests/docs are named in area notes by hand


@dataclass
class Report:
    missing_paths: list[str] = field(default_factory=list)
    lost_notes: list[str] = field(default_factory=list)
    oversize: list[str] = field(default_factory=list)
    unlisted: list[str] = field(default_factory=list)

    def clean(self) -> bool:
        return not (self.missing_paths or self.lost_notes or self.oversize or self.unlisted)


def _map_notes(brain_dir: Path) -> list[Path]:
    if not brain_dir.is_dir():
        return []
    return [p for p in sorted(brain_dir.glob("Map*.md")) if p.name == "Map.md" or brain_rules._AREA.match(p.name)]


def _read(p: Path) -> str:
    try:
        return p.read_text()
    except (OSError, UnicodeDecodeError):
        return ""


def _tracked(repo: Path) -> list[str] | None:
    try:
        top = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=30)
        # A plain dir inside some other work tree must not list that tree's files.
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != Path(repo).resolve():
            return None
        r = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return [ln for ln in r.stdout.splitlines() if ln]


def _is_source(path: str) -> bool:
    return path.startswith(_SOURCE_DIRS) and PurePosixPath(path).suffix in SOURCE_EXT \
        and "__pycache__" not in path and PurePosixPath(path).name != "__init__.py"


def _covered(path: str, named: set[str]) -> bool:
    if path in named:
        return True
    return any(n.endswith("/") and path.startswith(n) for n in named)


def check(brain_dir: Path, repo: Path, max_lines: int) -> Report:
    brain_dir, repo = Path(brain_dir), Path(repo)
    rep = Report()
    named: set[str] = set()
    for note in _map_notes(brain_dir):
        text = _read(note)
        named.update(brainprune.named(text))
        for p in row_paths(text):
            if not (repo / p).exists():
                rep.missing_paths.append(f"{note.stem}: {p}")
    rep.lost_notes = brainlinks.lost(brain_dir)
    if brain_dir.is_dir():
        for f in sorted(brain_dir.glob("*.md")):
            n = len(_read(f).splitlines())
            if n > max_lines:
                rep.oversize.append(f"{f.stem}: {n} lines (limit {max_lines})")
    tracked = _tracked(repo)
    if tracked is not None:
        rep.unlisted = [p for p in tracked if _is_source(p) and not _covered(p, named)]
    return rep


def split_oversize(brain_dir: Path, max_lines: int, day: str) -> list[str]:
    """Fix existing oversize notes without AI: Log/Decisions move older entries to archives, any other valid
    note becomes an index plus sub-notes. Sub-notes are written first and the index last, so a crash never
    leaves an index linking missing notes. Returns report lines; `[]` when nothing is over `max_lines`."""
    from . import brainsplit
    brain_dir = Path(brain_dir)
    if not brain_dir.is_dir():
        return []
    out: list[str] = []
    for f in sorted(brain_dir.glob("*.md")):
        if f.is_symlink() or not f.is_file() or not brain.valid_name(f.name) or brainsplit._ARCHIVE.match(f.name):
            continue
        text = _read(f)
        if len(text.splitlines()) <= max_lines:
            continue
        if f.name in brainsplit._ARCHIVE_KINDS:
            made = brainsplit.archive(brain_dir, f.name, max_lines, day)
            if made:
                out.append(f"{f.stem}: moved older entries to {', '.join(m[:-3] for m in made)}")
            continue
        taken = [p.stem for p in brain_dir.glob("*.md")]
        parts = brainsplit.split_note(f.name, text, max_lines, day, taken)
        if len(parts) <= 1:
            continue
        items = list(parts.items())
        for name, body in items[1:] + items[:1]:
            brain._write_atomic(brain_dir / name, body)
        out.append(f"{f.stem}: split into {len(parts) - 1} sub-notes")
    if out:
        brainsplit.fix_section_links(brain_dir)
    return out


def _common(a: str, b: str) -> int:
    n = 0
    for x, y in zip(PurePosixPath(a).parts[:-1], PurePosixPath(b).parts[:-1]):
        if x != y:
            break
        n += 1
    return n


def _best_note(brain_dir: Path, path: str) -> Path:
    best, score = brain_dir / "Map.md", 0
    for note in _map_notes(brain_dir):
        if note.name == "Map.md":
            continue
        s = max((_common(path, p) for p in row_paths(_read(note))), default=0)
        if s > score:
            best, score = note, s
    return best


def _add_rows(text: str, rows: list[str]) -> str:
    lines = text.rstrip("\n").split("\n") if text else []
    if SECTION in lines:
        i = lines.index(SECTION) + 1
        end = i
        while i < len(lines) and not lines[i].startswith("## "):
            if lines[i].strip():
                end = i + 1
            i += 1
        lines[end:end] = rows
    else:
        lines += ["", SECTION, "| path | purpose |", "| --- | --- |"] + rows
    return "\n".join(lines) + "\n"


def _placeholder_row(path: str) -> str:
    return f"| `{path}` | {PLACEHOLDER} |"


def _placeholder_path(line: str) -> str | None:
    """The path of a row koi added and nobody has described yet, else None."""
    paths = row_paths(line)
    return paths[0] if paths and line.strip() == _placeholder_row(paths[0]) else None


def _write_dated(note: Path, text: str, day: str) -> None:
    front, body = brain._split_frontmatter(text)
    brain._write_atomic(note, brain_rules._with_updated(front, day) + body if front else text)


def fix_paths(brain_dir: Path, repo: Path, day: str) -> list[str]:
    """Correct the table paths of moved and split files and take out those of deleted files, also from plain lists
    of paths; one line per change. Only what git shows: a path it never knew, or one that an unmerged branch
    has, stays."""
    brain_dir, repo = Path(brain_dir), Path(repo)
    tracked = _tracked(repo)
    if tracked is None:
        return []
    now: dict[str, list[str]] = {}
    looked: set[str] = set()
    kept: set[str] | None = None  # asked only when a file was deleted
    changes: list[str] = []
    notes = _map_notes(brain_dir)
    for note in notes:
        text = _read(note)
        rows = set(row_paths(text))
        for p in dict.fromkeys(row_paths(text) + brainprune.list_paths(text)):
            if (repo / p).exists():
                continue
            if p not in looked:
                looked.add(p)
                new = brainpaths.resolve(repo, p, tracked)
                if new == [] and kept is None:
                    kept = brainpaths.on_branches(repo)
                if new and all(brainprune.is_repo_path(n) and (repo / n).exists() for n in new) \
                        or new == [] and kept is not None and p not in kept:
                    now[p] = new
            if now.get(p) and p in rows:  # a list entry is only taken out, never renamed
                changes.append(f"{note.stem}: {p} -> {', '.join(now[p])}")
            elif now.get(p) == []:
                changes.append(f"{note.stem}: removed {p} (deleted in git)")
    if now:
        # The corrected row describes the file, so a placeholder row koi added for its new path goes.
        drop = {_placeholder_row(p) for new in now.values() for p in new}
        for note in notes:
            text = _read(note)
            new_text = brainprune.rewrite(text, now, drop)
            if new_text != text:
                _write_dated(note, new_text, day)
    return changes


def drop_placeholders(brain_dir: Path, repo: Path, day: str) -> list[str]:
    """Take out koi's own placeholder rows whose file is gone or is named elsewhere in the map notes, so the
    list of undescribed files shrinks when somebody describes them; one line per dropped row."""
    brain_dir, repo = Path(brain_dir), Path(repo)
    if _tracked(repo) is None:
        return []
    texts = {note: _read(note) for note in _map_notes(brain_dir)}
    named: set[str] = set()
    for text in texts.values():
        named.update(brainprune.named("\n".join(ln for ln in text.split("\n") if not _placeholder_path(ln))))
    changes: list[str] = []
    for note, text in texts.items():
        kept: list[str] = []
        for line in text.split("\n"):
            path = _placeholder_path(line)
            if path and (_covered(path, named) or not (repo / path).exists()):
                changes.append(f"{note.stem}: dropped the placeholder of {path}")
            else:
                kept.append(line)
        new = "\n".join(kept)
        if new != text:
            _write_dated(note, new, day)
    return changes


def fix(brain_dir: Path, repo: Path, day: str) -> list[str]:
    """Correct moved paths and take out deleted ones, drop links to notes koi deleted and placeholder rows nobody
    needs, then append rows for unlisted files; one line per change. A second run changes nothing."""
    brain_dir = Path(brain_dir)
    changes = fix_paths(brain_dir, repo, day) + brainlinks.drop_links(brain_dir, day) \
        + drop_placeholders(brain_dir, repo, day)
    rep = check(brain_dir, repo, 10**9)
    by_note: dict[Path, list[str]] = {}
    for path in rep.unlisted:
        by_note.setdefault(_best_note(brain_dir, path), []).append(path)
    for note, paths in by_note.items():
        text = _read(note)
        if not note.is_file():
            continue
        new = _add_rows(text, [_placeholder_row(p) for p in paths])
        _write_dated(note, new, day)
        changes += [f"{note.stem}: added {p}" for p in paths]
    return changes


def attention(report: Report, brain_dir: Path | None = None) -> list[str]:
    """Readable lines for everything a human still has to look at."""
    lines = [f"missing path: {m}" for m in report.missing_paths]
    lines += [brainlinks.lost_line(n) for n in report.lost_notes]
    lines += [f"oversize note: {o}" for o in report.oversize]
    lines += [f"unlisted file: {u}" for u in report.unlisted]
    if brain_dir is not None:
        for note in _map_notes(Path(brain_dir)):
            for line in _read(note).splitlines():
                if PLACEHOLDER in line:
                    paths = row_paths(line)
                    if paths:
                        lines.append(f"undescribed file: {note.stem}: {paths[0]}")
    return lines


def attention_for(text: str, areas: list[str], touches: list[str]) -> list[str]:
    """The lines of brain-attention.md a ticket can act on: those about the map note of one of its `areas`
    (or a sub-note of it) and those naming a file it `touches` (a path, folder or glob)."""
    notes = {f"map - {a.strip().lower()}" for a in areas}
    kept = []
    for line in text.splitlines():
        if not line.startswith("- "):
            continue
        kind, _, rest = line[2:].partition(": ")
        note, path = ("", rest) if kind == "unlisted file" else rest.partition(": ")[::2]
        note, path = note.lower(), "" if kind in ("lost note", "oversize note") else path  # those name no file
        if any(note == n or note.startswith(f"{n} - ") for n in notes) or path and any(
                path == t or fnmatchcase(path, t) or path.startswith(t.rstrip("/") + "/") for t in touches if t):
            kept.append(line[2:])
    return kept


def write_attention(path: Path, lines: list[str]) -> None:
    path = Path(path)
    if not lines:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    brain._write_atomic(path, "# Brain needs attention\n\n" + "\n".join(f"- {ln}" for ln in lines) + "\n")
