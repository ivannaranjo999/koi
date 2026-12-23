"""Knowledge sources: notes from outside the repo (`knowledge.sources`) that agents read first.

Host-side code (stdlib only, no AI). `normalize` -> `scan` -> `for_run`. Every run gets its own copy in
`<workdir>/knowledge/<name>`, never a mount: a mount cannot be read-only with the local runner and would show
what a vault keeps beside its notes (Obsidian plugins store API keys in `.obsidian/`). See docs/knowledge.md.
"""
from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from koi import mount_copy, mounts

KEY = "knowledge.sources"
FOLDER = "knowledge"  # in the run's folder; also in `RUN_COPIES`, so it goes when the run ends
EXPECTED = "a YAML list, e.g. [~/notes/style.md, {path: ~/vault, read_first: [Agent Brief.md]}]"
NOTE_SUFFIXES = (".md", ".markdown", ".txt", ".canvas")
MAX_MB = 20  # notes per source


class Unusable(Exception):
    """Why a source is left out, in words for a person."""


@dataclass(frozen=True)
class Source:
    host: Path
    name: str  # unique in the run's knowledge folder
    read_first: tuple[str, ...] = ()  # relative to the source


@dataclass(frozen=True)
class Copy:
    """What one run got: names relative to the run's knowledge folder, for the prompt."""
    name: str
    folder: bool
    read_first: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()  # `read_first` files that are not among the notes


# ------------------------------------------------------------------ parse
def _first(raw: Any, path: str, key: str) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise ValueError(f"{key}: read_first of {path} must be a list of files, got {raw!r}")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip() or not item.isprintable():
            raise ValueError(f"{key}: read_first of {path}: a file must be non-empty text on one line, got {item!r}")
        rel = PurePosixPath(item.strip())
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise ValueError(f"{key}: read_first of {path}: {item!r} must be a file inside the source "
                             "(relative, without ..)")
        out.append(rel.as_posix())
    return tuple(dict.fromkeys(out))


def _entry(raw: Any, key: str = KEY) -> tuple[str, tuple[str, ...]]:
    if isinstance(raw, str):
        path, first = raw, []
    elif isinstance(raw, dict):
        extra = set(raw) - {"path", "read_first"}
        if extra:
            raise ValueError(f"{key}: unknown key {', '.join(sorted(map(str, extra)))} (use path and read_first)")
        if "path" not in raw:
            raise ValueError(f"{key}: an entry needs a path: {raw!r}")
        path, first = raw["path"], raw.get("read_first", [])
    else:
        raise ValueError(f"{key}: an entry is a path or {{path, read_first}}, got {raw!r}")
    if not isinstance(path, str) or not path.strip() or not path.isprintable():
        raise ValueError(f"{key}: path must be non-empty text on one line, got {path!r}")
    return path.strip(), _first(first, path.strip(), key)


def validate(raw: Any, key: str = KEY) -> None:
    """Raise ValueError for a malformed list. Never looks at the disk (the dashboard container sees no vault)."""
    if raw is None:
        return
    if not isinstance(raw, list):
        raise ValueError(f"{key}: expected a list of paths or {{path, read_first}}, got {raw!r}")
    for item in raw:
        _entry(item, key)


def normalize(raw: Any, repo: Path) -> list[Source]:
    """Entries -> Sources: `~` expanded, relative paths resolved against `repo`, names made unique."""
    validate(raw)
    out: list[Source] = []
    used: set[str] = set()
    for item in raw or []:
        text, first = _entry(item)
        p = Path(os.path.abspath(Path(repo).resolve() / os.path.expanduser(text)))
        base = p.name or "notes"
        stem, suffix = (p.stem, p.suffix) if p.suffix.lower() in NOTE_SUFFIXES else (base, "")
        name, n = base, 2
        while name.casefold() in used:  # casefold: macOS folders ignore case
            name, n = f"{stem}-{n}{suffix}", n + 1
        used.add(name.casefold())
        out.append(Source(p, name, first))
    return out


# ------------------------------------------------------------------ what may be copied
def _wanted(name: str) -> bool:
    return not name.startswith(".") and not mounts._secret_name(name)


def _note_size(path: Path) -> int | None:
    """Bytes of a note, or None for anything that is not one (a link, a FIFO, another file type)."""
    if path.suffix.lower() not in NOTE_SUFFIXES:
        return None
    info = path.lstat()
    return info.st_size if stat.S_ISREG(info.st_mode) else None


def scan(source: Source) -> tuple[Path, list[str], int]:
    """(real path, notes relative to it, parts that cannot be read). A file source has the one note `""`.

    Raises Unusable when the source as a whole must be left out. Only the source itself may be a link.
    """
    why = mounts.secret_place(source.host)
    if why:
        raise Unusable(f"refused: {why}")
    root = source.host.resolve()
    if not root.exists():
        raise Unusable("missing on this machine")
    if not os.access(root, os.R_OK):
        raise Unusable("cannot be read")
    cap = MAX_MB * 1024 * 1024
    too_large = Unusable(f"more than {MAX_MB} MB of notes")
    if not root.is_dir():
        if source.read_first:
            raise Unusable("read_first is only for a folder, this is a file")
        size = _note_size(root)
        if size is None:
            raise Unusable(f"not a text note ({', '.join(NOTE_SUFFIXES)})")
        if size > cap:
            raise too_large
        return root, [""], 0
    notes: list[str] = []
    errors: list[OSError] = []
    unreadable = total = 0
    for folder, dirs, files in os.walk(root, onerror=errors.append):  # never follows links
        dirs[:] = sorted(d for d in dirs if _wanted(d))
        for name in sorted(filter(_wanted, files)):
            path = Path(folder, name)
            try:
                size = _note_size(path)
            except OSError:  # gone since it was listed
                continue
            if size is None:
                continue
            if not os.access(path, os.R_OK):
                unreadable += 1
                continue
            total += size
            if total > cap:
                raise too_large
            notes.append(path.relative_to(root).as_posix())
    if not notes:
        raise Unusable(f"no readable notes in it ({', '.join(NOTE_SUFFIXES)})")
    return root, notes, unreadable + len(errors)


# ------------------------------------------------------------------ one run
def _copy_note(src: Path, dst: Path) -> bool:
    """Copy the text only (no mode, no links). False when `src` cannot be opened as a plain file any more."""
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # it may have changed since the scan
    except OSError:
        return False
    with open(fd, "rb") as reader:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        with open(dst, "xb") as writer:
            shutil.copyfileobj(reader, writer)
    return True


def _copy_source(source: Source, target: Path) -> tuple[Copy, int]:
    """(what the run got, notes left out). Raises Unusable or OSError; the caller clears `target`."""
    root, notes, left_out = scan(source)
    copied = {rel for rel in notes if _copy_note(root / rel, target / rel)}
    if not copied:
        raise Unusable("cannot be read")
    found = tuple(f for f in source.read_first if f in copied)
    missing = tuple(f for f in source.read_first if f not in copied)
    return Copy(source.name, notes != [""], found, missing), left_out + len(notes) - len(copied)


def for_run(cfg: Any, workdir: Path, store_event: Callable[[str, str], None]) -> list[Copy]:
    """Copy every source into `<workdir>/knowledge/`. Never raises: what fails is a `knowledge_error` event."""
    out: list[Copy] = []
    try:
        for source in normalize(cfg.knowledge.sources, cfg.repo):
            target = Path(workdir) / FOLDER / source.name
            try:
                copy, left_out = _copy_source(source, target)
            except Exception as e:  # noqa: BLE001  notes never stop a run
                mount_copy.discard([target])
                why = str(e) if isinstance(e, Unusable) else f"could not be copied ({type(e).__name__}: {e})"
                store_event("knowledge_error", f"{source.host}: {why}")
                continue
            out.append(copy)
            if left_out:
                store_event("knowledge_error", f"{source.host}: {left_out} file(s) or folder(s) could not be read")
    except Exception as e:  # noqa: BLE001
        store_event("knowledge_error", f"knowledge sources skipped: {type(e).__name__}: {e}")
    return out
