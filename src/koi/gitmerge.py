"""Merges: in a scratch repo, conflicts and union files, publishing a merge, and moving branches forward (never
forced)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from koi import gitcore, gitremote, gitworkspace

MAX_LOOK_BACK = 100  # commits on a ticket's files in which koi looks for its squashed or rebased changes


def merge_in_workspace(host: Path, ws: Path, base: str, branch: str, message: str,
                       trailers: list[str] | None = None, author: str | None = None) -> tuple[bool, str]:
    """Check out `base` in a fresh ws and merge the branch with a merge commit.

    Returns (True, merged sha) or (False, conflicting file list). The host repo is not touched.
    """
    gitworkspace.prepare_workspace(host, ws, base, None, trailers, author)
    gitcore.git("fetch", "-q", str(host), f"+refs/heads/{branch}:refs/heads/{branch}", cwd=ws)
    return merge_into_workspace(ws, branch, message)


def branch_base(git_cfg, hotfix: bool = False) -> str:
    """Branch a ticket starts from: the release branch for a hotfix, else the work branch (`git_cfg` = `cfg.git`)."""
    return git_cfg.release_branch if hotfix else git_cfg.work_branch


def merge_back(host: Path, ws: Path, release_branch: str, dev_branch: str, message: str | None = None,
               trailers: list[str] | None = None, author: str | None = None) -> tuple[bool, str]:
    """Merge the release branch into the work branch in ws so a hotfix reaches dev.

    (True, sha) or (False, conflict message); a conflict is aborted, never left half-merged. Nothing is
    published or pushed; the caller advances the branch."""
    message = message or f"Merge {release_branch} back into {dev_branch}"
    gitworkspace.prepare_workspace(host, ws, f"refs/heads/{dev_branch}", None, trailers, author)
    gitcore.git("fetch", "-q", str(host), f"+refs/heads/{release_branch}:refs/heads/{release_branch}", cwd=ws)
    ok, info = merge_into_workspace(ws, release_branch, message)
    if not ok:
        return False, f"merging {release_branch} into {dev_branch} conflicts: {info}"
    return True, info


def is_union_file(cwd: Path, path: str) -> bool:
    """True for CHANGELOG.md and for files whose `merge` attribute is `union`."""
    if path == "CHANGELOG.md":
        return True
    out = gitcore.git("check-attr", "merge", "--", path, cwd=cwd, check=False)
    return out.rsplit(":", 1)[-1].strip() == "union"


def _resolve_union(ws: Path, files: list[str]) -> bool:
    """Resolve a conflicted merge in `ws` by keeping both sides' lines, but only if every conflicted
    file is a union file with content on both sides. Returns False (nothing changed) otherwise."""
    if not all(is_union_file(ws, f) for f in files):
        return False
    stages = {}
    for f in files:
        ls = gitcore.git("ls-files", "-u", "--", f, cwd=ws, check=False)
        nums = {line.split()[2] for line in ls.splitlines() if line.strip()}
        if not {"2", "3"} <= nums:
            return False  # delete/modify conflict: a human decision
        stages[f] = "1" in nums
    for f in files:
        blobs = []
        for n in ("1", "2", "3"):
            proc = subprocess.run(["git", "show", f":{n}:{f}"], cwd=ws, capture_output=True)
            blobs.append(proc.stdout if proc.returncode == 0 else b"")
        tmp = ws / ".git" / "koi-union"
        tmp.mkdir(exist_ok=True)
        paths = []
        for n, data in zip(("base", "ours", "theirs"), (blobs[0], blobs[1], blobs[2])):
            (tmp / n).write_bytes(data)
            paths.append(str(tmp / n))
        proc = subprocess.run(["git", "merge-file", "--union", "-p", paths[1], paths[0], paths[2]],
                              cwd=ws, capture_output=True)
        if proc.returncode < 0 or proc.returncode > 127:
            return False
        (ws / f).write_bytes(proc.stdout)
        gitcore.git("add", "--", f, cwd=ws)
    return True


def save_resolution(host: Path, ws: Path, branch: str, remote: str | None) -> None:
    """Move the host's ticket branch forward to the merge commit in ws whose second parent is the branch (a solved
    conflict), and push it when the branch is already on the remote. Raises when the branch moved meanwhile."""
    gitcore.git("fetch", "-q", str(ws), "+HEAD:refs/koi/update", cwd=host)
    try:
        tip = gitcore.git("rev-parse", f"refs/heads/{branch}", cwd=host)
        if tip != gitcore.git("rev-parse", "HEAD", cwd=ws):  # else already saved, before koi was killed
            if tip != gitcore.git("rev-parse", "HEAD^2", cwd=ws):
                raise gitcore.GitError(f"{branch} moved while its merge conflict was being solved")
            advance_local_branch(host, branch, "refs/koi/update")
    finally:
        gitcore.git("update-ref", "-d", "refs/koi/update", cwd=host, check=False)
    if remote and gitcore.ref_exists(host, f"refs/remotes/{remote}/{branch}"):
        gitremote.push(host, remote, branch, force_with_lease=False)


def publish_merge(host: Path, ws: Path, sha: str, remote: str | None, base_branch: str) -> None:
    """Bring the merge commit into the host repo and push it to the remote's base branch (never forced)."""
    gitcore.git("fetch", "-q", str(ws), f"+{sha}:refs/koi/merge", cwd=host)
    if remote:
        gitcore.git("push", "-q", remote, f"refs/koi/merge:refs/heads/{base_branch}", cwd=host)
        gitcore.git("fetch", "-q", remote, cwd=host)
    elif gitcore.current_branch(host) != base_branch:
        previous = gitcore.git("rev-parse", f"refs/heads/{base_branch}", cwd=host)
        gitcore.git("update-ref", f"refs/heads/{base_branch}", sha, previous, cwd=host)  # fails if it moved meanwhile
    elif not gitcore.git("status", "--porcelain", "--untracked-files=no", cwd=host):
        gitcore.git("merge", "-q", "--ff-only", "refs/koi/merge", cwd=host)  # local-only repo: fast-forward the checkout
    else:
        raise gitcore.GitError(f"{base_branch} is checked out in {host} with local changes and there is no remote: "
                               f"merge it yourself (git merge --ff-only {sha})")
    gitcore.git("update-ref", "-d", "refs/koi/merge", cwd=host, check=False)


def merge_into_workspace(ws: Path, ref: str, message: str) -> tuple[bool, str]:
    """Merge `ref` into the checked-out ws (merge commit). Union files are resolved; otherwise abort.

    Returns (True, sha) or (False, conflicting files)."""
    proc = gitcore.run("merge", "--no-ff", "-m", message, ref, cwd=ws)
    if proc.returncode == 0:
        return True, gitcore.git("rev-parse", "HEAD", cwd=ws)
    files = gitcore.git("diff", "--name-only", "--diff-filter=U", cwd=ws, check=False)
    if files and _resolve_union(ws, files.splitlines()):
        gitcore.git("-c", "core.editor=true", "commit", "--no-edit", "--cleanup=strip", "-q", cwd=ws)
        return True, gitcore.git("rev-parse", "HEAD", cwd=ws)
    gitcore.git("merge", "--abort", cwd=ws, check=False)
    return False, files or proc.stdout.strip() or proc.stderr.strip()


def merge_keep_conflict(ws: Path, ref: str, message: str) -> tuple[bool, str | list[str]]:
    """Merge `ref` into the checked-out ws (merge commit, diff3 markers) and leave a conflict IN PLACE.

    Returns (True, merged sha) or (False, conflicted files); the ws then stays mid-merge so the conflict
    rules (`conflicts.py`) or the resolver agent can act on it. A failure that is not a content conflict
    (e.g. untracked files in the way) aborts the merge and raises GitError."""
    proc = gitcore.run("-c", "merge.conflictStyle=diff3", "merge", "--no-ff", "-m", message, ref, cwd=ws)
    if proc.returncode == 0:
        return True, gitcore.git("rev-parse", "HEAD", cwd=ws)
    files = unmerged_files(ws)
    if not files:
        gitcore.git("merge", "--abort", cwd=ws, check=False)
        raise gitcore.GitError(f"git merge {ref}: {proc.stderr.strip() or proc.stdout.strip()}")
    return False, files


def unmerged_files(ws: Path) -> list[str]:
    """Files still conflicted in the ws index."""
    return [f for f in gitcore.git("diff", "--name-only", "--diff-filter=U", cwd=ws, check=False).splitlines() if f]


def merging(ws: Path) -> bool:
    """True while the ws is in the middle of a merge (MERGE_HEAD exists)."""
    return gitcore.ref_exists(ws, "MERGE_HEAD")


def abort_merge(ws: Path) -> None:
    gitcore.git("merge", "--abort", cwd=ws, check=False)


def conclude_merge(ws: Path) -> str:
    """Commit a merge whose conflicts are all resolved and staged. Returns the merge sha."""
    gitcore.git("-c", "core.editor=true", "commit", "--no-edit", "--cleanup=strip", "-q", cwd=ws)
    return gitcore.git("rev-parse", "HEAD", cwd=ws)


def advance_local_branch(host: Path, branch: str, ref: str) -> None:
    """Move a local branch to `ref` without a remote, only forward and never forced.

    Not checked out: update-ref with the old value (fails if it moved meanwhile). Checked out with a clean
    tree: fast-forward the checkout. Checked out with local changes: GitError."""
    sha = gitcore.git("rev-parse", f"{ref}^{{commit}}", cwd=host)
    if not gitcore.ref_exists(host, f"refs/heads/{branch}"):
        gitcore.git("update-ref", f"refs/heads/{branch}", sha, "", cwd=host)
        return
    previous = gitcore.git("rev-parse", f"refs/heads/{branch}", cwd=host)
    if previous == sha:
        return
    if not gitcore.is_ancestor(host, previous, sha):
        raise gitcore.GitError(f"{branch} is not an ancestor of {sha[:12]}: refusing to move it (no force)")
    if gitcore.current_branch(host) != branch:
        gitcore.git("update-ref", f"refs/heads/{branch}", sha, previous, cwd=host)
    elif not gitcore.git("status", "--porcelain", "--untracked-files=no", cwd=host):
        gitcore.git("merge", "-q", "--ff-only", sha, cwd=host)
    else:
        raise gitcore.GitError(f"{branch} is checked out in {host} with local changes and there is no remote: "
                               f"move it yourself (git merge --ff-only {sha})")


def fast_forward_checkout(host: Path, remote: str, base_branch: str) -> bool:
    """If the host has the base branch checked out with no local changes, fast-forward it. Never forces."""
    if gitcore.current_branch(host) != base_branch or gitcore.git("status", "--porcelain", "--untracked-files=no", cwd=host):
        return False
    proc = gitcore.run("merge", "-q", "--ff-only", f"refs/remotes/{remote}/{base_branch}", cwd=host)
    return proc.returncode == 0


def update_branch(host: Path, ws: Path, branch: str, base: str, message: str,
                  remote: str | None = None) -> tuple[str, str]:
    """Bring a ticket branch up to date with `base` by merging base INTO it, in the scratch workspace `ws`.

    Never rebases, never forces, never touches the host working tree (unless the branch is checked out there
    with a clean tree, see `advance_local_branch`). A branch with no commits of its own is fast-forwarded.
    Union files (CHANGELOG.md) are resolved. Returns one of:
      ("uptodate", head sha)   base is already in the branch: nothing done
      ("clean", new head sha)  the host branch moved forward; pushed (plain push) when `remote` is given
                               and the branch is already on it. A push failure raises GitError after the
                               local branch moved.
      ("conflict", files)      nothing changed anywhere
    The caller removes `ws`."""
    ref = f"refs/heads/{branch}"
    if not gitcore.ref_exists(host, ref):
        raise gitcore.GitError(f"branch {branch} does not exist")
    head = gitcore.git("rev-parse", ref, cwd=host)
    if gitcore.is_ancestor(host, base, ref):
        return "uptodate", head
    gitworkspace.prepare_workspace(host, ws, base, branch)
    if gitcore.is_ancestor(ws, "HEAD", "refs/remotes/origin/main"):
        new = gitcore.git("rev-parse", "refs/remotes/origin/main", cwd=ws)  # no own commits: fast-forward
    else:
        ok, info = merge_into_workspace(ws, "refs/remotes/origin/main", message)
        if not ok:
            return "conflict", info
        new = info
    gitcore.git("fetch", "-q", str(ws), f"+{new}:refs/koi/update", cwd=host)
    try:
        if gitcore.git("rev-parse", ref, cwd=host) != head:
            raise gitcore.GitError(f"{branch} moved while it was being updated")
        advance_local_branch(host, branch, "refs/koi/update")
    finally:
        gitcore.git("update-ref", "-d", "refs/koi/update", cwd=host, check=False)
    if remote and gitcore.ref_exists(host, f"refs/remotes/{remote}/{branch}"):
        gitremote.push(host, remote, branch, force_with_lease=False)
    return "clean", new


def merges_cleanly(host: Path, branch: str, base: str) -> bool | None:
    """True if the branch merges into base without conflicts, False if not, None if unknown (git < 2.38)."""
    proc = gitcore.run("merge-tree", "--write-tree", "--name-only", "--no-messages", f"refs/heads/{branch}", base, cwd=host)
    if proc.returncode == 1:
        # conflicts only in CHANGELOG.md / union files are resolved by the coordinator itself
        names = [n for n in proc.stdout.splitlines()[1:] if n.strip()]
        return bool(names) and all(is_union_file(host, n) for n in names)
    return {0: True}.get(proc.returncode)


def changed_since(host: Path, old: str, branch: str, base: str) -> list[str]:
    """Files in which `branch` differs from its earlier commit `old`, without what came in from `base` meanwhile:
    `old` is merged with the part of `base` the branch has now, and that tree is compared with the branch. A file
    where this merge conflicts counts as changed unless the branch has the version of `old`. Raises GitError when git
    cannot tell (commit gone, no common history, git < 2.38)."""
    ref = f"refs/heads/{branch}"
    came_in = gitcore.git("merge-base", ref, base, cwd=host)
    proc = gitcore.run("merge-tree", "--write-tree", "--name-only", "--no-messages", old, came_in, cwd=host)
    if proc.returncode not in (0, 1) or not proc.stdout.strip():
        raise gitcore.GitError(f"git merge-tree: {proc.stderr.strip() or 'no result'}")
    out = gitcore.git("diff-tree", "-r", "-z", "--name-only", "--no-renames", "--ignore-submodules=none",
                      proc.stdout.split()[0], f"{ref}^{{tree}}", cwd=host)
    return [f for f in out.split("\0") if f]


def branch_ref(host: Path, branch: str, remote: str) -> str:
    """The ref of a ticket's branch: the local one, else the copy koi knows of the remote; "" when both are gone."""
    refs = (f"refs/heads/{branch}", f"refs/remotes/{remote}/{branch}")
    return next((r for r in refs if gitcore.ref_exists(host, r)), "")


def is_merged(host: Path, branch: str, base: str, ticket_id: str, remote: str = "origin") -> bool:
    """Whether a person or koi merged the branch into base: with a merge commit, or (squashed, rebased) in a commit that
    names the ticket or has the same changes. Never a guess: when git cannot tell, or the branch
    is gone, the answer is no."""
    ref = branch_ref(host, branch, remote)
    if not ref:
        return False
    if gitcore.is_ancestor(host, ref, base):
        return True
    # only commits since the branch started: an existing project may have used the same id before
    log = gitcore.git("log", "--format=%s", "-n", "300", f"{ref}..{base}", "--", cwd=host, check=False)
    if any(re.match(rf"^\[?{re.escape(ticket_id)}\b", line) for line in log.splitlines()):
        return True
    return bool(log) and _changes_in(host, ref, base)


def _changes_in(host: Path, ref: str, base: str) -> bool:
    """Whether base got every change of the branch since both parted, under whatever title: at base, or at an earlier
    commit of it when others changed the same files later, merging the branch changes nothing. This is exact for a squash
    and for a rebase. Needs git 2.38; an older one never answers yes."""
    old = gitcore.git("merge-base", ref, base, cwd=host, check=False)
    files = [f for f in gitcore.git("diff", "-z", "--name-only", "--no-renames", old, ref, "--", cwd=host).split("\0")
             if f] if old else []
    if not files:
        return False  # no common history, or a branch that changes nothing
    touched = gitcore.git("rev-list", "-n", str(MAX_LOOK_BACK), f"{old}..{base}", "--",
                          *(f":(literal){f}" for f in files), cwd=host, check=False).split()
    return any(_adds_nothing(host, ref, commit) for commit in [base, *touched])


def _adds_nothing(host: Path, ref: str, commit: str) -> bool:
    merged = gitcore.run("merge-tree", "--write-tree", "--no-messages", commit, ref, cwd=host)
    return merged.returncode == 0 and merged.stdout.strip() == gitcore.git("rev-parse", f"{commit}^{{tree}}", cwd=host)
