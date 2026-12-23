"""Where did a file go? Finds the current path of a file a brain note still names by an old one, without AI.

Read-only git lookups. `resolve` answers only when there is exactly one sensible target; anything
ambiguous returns None and stays a warning for a person.
"""
from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath

MAX_HOPS = 10  # renames followed for one path
MAX_ADDED = 200  # added files compared with a removed one; a bigger commit only uses git's rename detection
SURE_RENAME = 90  # similarity (%) from which git's rename is taken without looking for other parts
SPLIT_SHARE = 0.5  # share of a new file's lines that must come from the removed file to count as a part of it
MIN_LINE = 4  # shorter lines (`}`, `*/`) say nothing about where a file came from


def _git(repo: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                           errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _removed_in(repo: Path, path: str) -> tuple[str | None, bool]:
    """(commit that removed `path`, whether the path is alive on another branch)."""
    sha = (_git(repo, "log", "-1", "--no-renames", "--diff-filter=D", "--format=%H", "HEAD", "--", path) or "").strip()
    if sha:
        return sha, False
    # Not in this checkout's history: a branch may have it (a note can be ahead of the checkout).
    out = _git(repo, "log", "--all", "-1", "--no-renames", "--name-status", "--format=%H", "--", path) or ""
    lines = [ln for ln in out.splitlines() if ln]
    if not lines:
        return None, False
    if any(ln.startswith("D\t") for ln in lines[1:]):
        return lines[0], False
    return None, True


def _lines(text: str | None) -> set[str]:
    return {s for ln in (text or "").splitlines() if len(s := ln.strip()) >= MIN_LINE}


def _successors(repo: Path, sha: str, path: str) -> list[str]:
    """Files that `path` became in commit `sha`: git's rename target plus the parts it was split into."""
    out = _git(repo, "diff-tree", "-r", "-z", "-M", "--no-rename-empty", "--diff-filter=ARD", "--name-status",
               "--no-commit-id", f"{sha}^", sha)
    fields = (out or "").split("\0")
    renamed: list[str] = []
    added: list[str] = []
    seen = False
    i = 0
    while i + 1 < len(fields):
        status, name = fields[i], fields[i + 1]
        i += 2
        if status.startswith("R"):
            target = fields[i]
            i += 1
            if name != path:
                continue
            if int(status[1:] or 0) >= SURE_RENAME:
                return [target]
            seen = True
            renamed.append(target)
        elif status == "A":
            added.append(name)
        elif name == path:
            seen = True
    if not seen:  # `path` was a directory, or nothing we know
        return []
    if len(added) <= MAX_ADDED:
        old = _lines(_git(repo, "show", f"{sha}^:{path}"))
        suffix = PurePosixPath(path).suffix
        for name in added:
            if not old or PurePosixPath(name).suffix != suffix:
                continue
            new = _lines(_git(repo, "show", f"{sha}:{name}"))
            if new and len(new & old) / len(new) >= SPLIT_SHARE:
                renamed.append(name)
    return renamed


def _same_name(repo: Path, path: str, files: set[str], sha: str | None) -> str | None:
    """The one tracked file called like `path` (`web/a.py` prefers `src/web/a.py` over `src/a.py`)."""
    hits = [f for f in files if f.endswith("/" + path)]
    if not hits:
        name = PurePosixPath(path).name
        hits = [f for f in files if PurePosixPath(f).name == name]
    if len(hits) != 1:
        return None
    # It already existed next to the removed file, so it is another file and not where that one went.
    if sha and _git(repo, "cat-file", "-e", f"{sha}^:{hits[0]}") is not None:
        return None
    return hits[0]


def resolve(repo: Path, path: str, tracked: list[str]) -> str | None:
    """The current path of the missing file `path`, or None when it is unknown or ambiguous.

    Git history comes first (a rename or split says more than a name), then a unique file with the same name."""
    if path.endswith("/") or ".." in PurePosixPath(path).parts:
        return None
    files = set(tracked)
    path = str(PurePosixPath(path))
    for _ in range(MAX_HOPS):
        if path in files:
            return path
        sha, elsewhere = _removed_in(repo, path)
        if elsewhere:
            return None
        found = _successors(repo, sha, path) if sha else []
        if len(found) != 1:
            return _same_name(repo, path, files, sha)
        path = found[0]
    return None
