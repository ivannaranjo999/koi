"""Git upkeep that costs no AI tokens (called by the idle-jobs runner, T-145, while koi is paused).

Deletes merged `koi/T-*` branches (local and remote), prunes stale remote-tracking refs and worktrees, removes
stale scratch checkouts under the runs dir and runs `git gc --auto`. Never touches unmerged branches, branches
of open tickets or anything koi did not create. One failing step never stops the others."""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from . import gitops

BRANCH_RE = re.compile(r"^koi/(T-\d+)(?:-.*)?$")
SCRATCH_RE = re.compile(r"^(integrate-.+|merge-.+|release(-.+)?)$")
STALE_SECONDS = 24 * 3600


def merged_ticket_branches(repo: Path, base: str, open_ids: set[str], protect: set[str]) -> list[str]:
    """Local koi/T-* branches already merged into `base`, whose ticket is not open and not in `protect`."""
    try:
        current = gitops.current_branch(repo)
    except gitops.GitError:
        current = ""
    out = gitops.git("for-each-ref", "--format=%(refname:short)", "refs/heads/koi/", cwd=repo, check=False)
    found = []
    for b in out.split():
        m = BRANCH_RE.match(b)
        if not m or b == current or b in protect or m.group(1) in open_ids:
            continue
        if gitops.is_merged(repo, b, base, m.group(1)):
            found.append(b)
    return found


def stale_scratch(runs_dir: Path, busy: set[Path], now: float | None = None) -> list[Path]:
    """Old scratch checkouts directly under runs_dir (never active run dirs, never anything outside)."""
    now = time.time() if now is None else now
    if not runs_dir.is_dir():
        return []
    root = runs_dir.resolve()
    busy_r = {p.resolve() for p in busy}
    found = []
    for p in sorted(runs_dir.iterdir()):
        if not SCRATCH_RE.match(p.name) or p.is_symlink() or not p.is_dir():
            continue
        r = p.resolve()
        if r.parent != root or r in busy_r or now - p.stat().st_mtime < STALE_SECONDS:
            continue
        found.append(p)
    return found


def cleanup(repo: Path, remote: str, base: str, protect: set[str], runs_dir: Path, open_ids: set[str],
            busy: set[Path], push: bool = True, dry_run: bool = False, now: float | None = None) -> dict:
    """Run every step; returns {"branches": [...], "dirs": [...], "errors": [...]} (what was / would be removed)."""
    res: dict = {"branches": [], "dirs": [], "errors": [], "dry_run": dry_run}
    has_remote = gitops.has_remote(repo, remote)
    try:
        branches = merged_ticket_branches(repo, base, open_ids, protect)
    except gitops.GitError as e:
        branches = []
        res["errors"].append(f"list branches: {e}")
    for b in branches:
        res["branches"].append(b)
        if dry_run:
            continue
        try:
            gitops.delete_branch(repo, b, remote if has_remote and push else None)
        except (gitops.GitError, OSError) as e:
            res["errors"].append(f"delete {b}: {e}")
    try:
        dirs = stale_scratch(runs_dir, busy, now)
    except OSError as e:
        dirs = []
        res["errors"].append(f"scan {runs_dir}: {e}")
    for d in dirs:
        res["dirs"].append(d.name)
        if not dry_run:
            try:
                shutil.rmtree(d)
            except OSError as e:
                res["errors"].append(f"remove {d.name}: {e}")
    if not dry_run:
        steps = [("worktree prune", ("worktree", "prune"))]
        if has_remote:
            steps.insert(0, ("remote prune", ("remote", "prune", remote)))
        steps.append(("gc", ("gc", "--auto", "--quiet")))
        for name, args in steps:
            try:
                gitops.git(*args, cwd=repo)
            except (gitops.GitError, OSError) as e:
                res["errors"].append(f"{name}: {e}")
    return res


def retire_branch(repo: Path, branch: str, ticket_id: str, remote: str | None) -> str | None:
    """Keep a branch as the local tag `dropped/<ticket>` (`-2`, `-3`, ... when that is taken by other work) and delete
    it, also on `remote`. Returns the tag, None when the branch does not exist. Undo: `git branch NAME TAG`."""
    refs = [f"refs/heads/{branch}"] + ([f"refs/remotes/{remote}/{branch}"] if remote else [])
    ref = next((r for r in refs if gitops.ref_exists(repo, r)), None)
    if ref is None:
        return None
    sha, n = gitops.git("rev-parse", ref, cwd=repo), 1
    tag = f"dropped/{ticket_id}"
    while gitops.ref_exists(repo, f"refs/tags/{tag}") and gitops.git("rev-parse", f"refs/tags/{tag}", cwd=repo) != sha:
        n += 1
        tag = f"dropped/{ticket_id}-{n}"
    gitops.git("update-ref", f"refs/tags/{tag}", sha, cwd=repo)  # never signed, whatever the user's git config says
    gitops.delete_branch(repo, branch, remote)
    return tag
