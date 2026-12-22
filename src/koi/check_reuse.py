"""When does a full check still count after the branches moved? Git only: no Board, no Store.

The one place for the "do these changes overlap" rule. When git cannot answer, the answer is "not valid"."""

from __future__ import annotations

import subprocess
from pathlib import Path

from koi import gitops


def overlap(repo: Path, mine: set[str], landed: set[str]) -> set[str]:
    """Files both sides changed, without union files (CHANGELOG.md, `merge=union`): both sides' lines are kept."""
    return {f for f in mine & landed if not gitops.is_union_file(repo, f)}


def same_work(repo: Path, old_sha: str, tip: str, base: str) -> bool:
    """True when `tip` is `old_sha`, or `old_sha` plus only a merge of `base` (union files may differ)."""
    if tip == old_sha:
        return True
    try:
        if not gitops.is_ancestor(repo, old_sha, tip):
            return False
        merged = gitops.git("merge-base", tip, base, cwd=repo)
        proc = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", old_sha, merged],
                              cwd=repo, capture_output=True, text=True)
        if proc.returncode not in (0, 1):  # git cannot tell (e.g. older than 2.38)
            return False
        lines = proc.stdout.splitlines()
        if proc.returncode == 1:  # conflicts: only union files can have been resolved without a decision
            conflicted = lines[1:lines.index("")] if "" in lines else lines[1:]
            if not all(gitops.is_union_file(repo, f) for f in conflicted):
                return False
        return not any(not gitops.is_union_file(repo, f) for f in _changed(repo, lines[0], tip))
    except (gitops.GitError, IndexError):
        return False


def still_valid(repo: Path, rec: dict, tip: str, base: str) -> bool:
    """Does the check recorded on `rec["sha"]` merged with `rec["base"]` still cover `tip` merged with `base`?"""
    sha, old_base = rec.get("sha"), rec.get("base")
    if not sha or not old_base or not tip or not base or not same_work(repo, sha, tip, base):
        return False
    if old_base == base:
        return True
    try:
        return not overlap(repo, _changed(repo, f"{base}...{tip}"), _changed(repo, old_base, base))
    except gitops.GitError:  # an unknown commit must not read as "no overlap"
        return False


def _changed(repo: Path, *refs: str) -> set[str]:
    """Names that differ (both names of a rename); raises when git cannot tell."""
    out = gitops.git("diff", "--name-only", "--no-renames", *refs, cwd=repo)
    return {line for line in out.splitlines() if line}
