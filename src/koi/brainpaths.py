"""Where did a file go? Finds the current path of a file a brain note still names by an old one, without AI.

Read-only git lookups. `resolve` tells a moved, a split and a deleted file apart; anything ambiguous returns None
and stays a warning for a person. `on_branches` = which files an unmerged branch would bring back.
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


def _removed_in(repo: Path, path: str) -> tuple[str | None, str]:
    """The commit that removed `path` and where git knows the path from: `head` = HEAD's own history, `branch` =
    only another branch's history. Without a commit: `alive` (HEAD or a branch has it) or `unknown`."""
    if _git(repo, "cat-file", "-e", f"HEAD:{path}") is not None:  # only the working tree lacks it
        return None, "alive"
    sha = (_git(repo, "log", "-1", "--no-renames", "--diff-filter=D", "--format=%H", "HEAD", "--", path) or "").strip()
    if sha:
        return sha, "head"
    # Not in this checkout's history: a branch may have it (a note can be ahead of the checkout).
    out = _git(repo, "log", "--all", "-1", "--no-renames", "--name-status", "--format=%H", "--", path) or ""
    lines = [ln for ln in out.splitlines() if ln]
    if not lines:
        return None, "unknown"
    if any(ln.startswith("D\t") for ln in lines[1:]):
        return lines[0], "branch"
    return None, "alive"


def _lines(text: str | None) -> set[str]:
    return {s for ln in (text or "").splitlines() if len(s := ln.strip()) >= MIN_LINE}


def _successors(repo: Path, sha: str, path: str) -> list[str] | None:
    """Files that `path` became in commit `sha`: git's rename target plus the parts it was split into.
    None when git does not show what the commit did to it."""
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
        return None
    if len(added) > MAX_ADDED:
        return renamed or None  # the added files were not compared, so "nothing" would be a guess
    old = _lines(_git(repo, "show", f"{sha}^:{path}"))
    suffix = PurePosixPath(path).suffix
    for name in added:
        if not old or PurePosixPath(name).suffix != suffix:
            continue
        new = _lines(_git(repo, "show", f"{sha}:{name}"))
        if new and len(new & old) / len(new) >= SPLIT_SHARE:
            renamed.append(name)
    return list(dict.fromkeys(renamed))


def _same_name(repo: Path, path: str, files: set[str], sha: str | None) -> list[str] | None:
    """The one tracked file called like `path` (`web/a.py` prefers `src/web/a.py` over `src/a.py`). Empty: no file
    can be it; None: more than one could."""
    hits = [f for f in files if f.endswith("/" + path)]
    if not hits:
        name = PurePosixPath(path).name
        hits = [f for f in files if PurePosixPath(f).name == name]
    if sha and hits:
        # What already existed next to the removed file is another file and not where that one went.
        before = _git(repo, "ls-tree", "-r", "-z", "--name-only", f"{sha}^")
        if before is None:
            return None
        if not set(hits) - set(before.split("\0")):
            return []
    return hits if len(hits) < 2 else None


def _follow(repo: Path, path: str, files: set[str], hops: int) -> list[str] | None:
    """Where `path` is now: its current paths, none when HEAD's history deleted it for good, None when unknown."""
    if path in files:
        return [path]
    if not hops:
        return None
    sha, where = _removed_in(repo, path)
    if where == "alive":
        return None
    parts = _successors(repo, sha, path) if sha else None
    if parts:
        ends = [_follow(repo, p, files, hops - 1) for p in parts]
        if any(e is None for e in ends):
            return None
        found = sorted({p for e in ends if e for p in e})
    else:
        found = _same_name(repo, path, files, sha)
    if found == [] and (parts is None or where != "head"):
        return None  # nobody saw it go: not known to git, or deleted only on another branch
    return found


def resolve(repo: Path, path: str, tracked: list[str]) -> list[str] | None:
    """The current paths of the missing file `path`: one for a moved file, more for a split one, `[]` when HEAD's
    history deleted it and nothing took its place, None when that is unknown or ambiguous.

    Git history comes first (a rename or split says more than a name), then a unique file with the same name."""
    if path.endswith("/") or ".." in PurePosixPath(path).parts:
        return None
    return _follow(repo, str(PurePosixPath(path)), set(tracked), MAX_HOPS)


def on_branches(repo: Path) -> set[str] | None:
    """Files that unmerged branches (local or of a remote) added or changed since they left HEAD's history: merging
    one brings the file back. An old branch that only still has its untouched copy does not. None: git cannot say."""
    refs = _git(repo, "for-each-ref", "--no-merged=HEAD", "--format=%(objectname)", "refs/heads", "refs/remotes")
    if refs is None:
        return None
    found: set[str] = set()
    for sha in dict.fromkeys(refs.split()):
        if _git(repo, "merge-base", "HEAD", sha) is None:  # no common history: every file of it is new
            out = _git(repo, "ls-tree", "-r", "-z", "--name-only", sha)
        else:
            out = _git(repo, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=d", f"HEAD...{sha}")
        if out is None:
            return None
        found.update(out.split("\0"))
    return found
