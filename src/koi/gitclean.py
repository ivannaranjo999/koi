"""Git steps that put away ticket branches: which `koi/T-*` branches are left, is their work merged, delete one, and
the worktree entries of koi whose folder is gone. Which tickets are finished is decided in `koi.finished_branches`."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import gitops, gitcore

BRANCH_RE = re.compile(r"^koi/(T-\d+)(?:-.*)?$")


@dataclass(frozen=True)
class TicketBranch:
    name: str  # koi/T-3-title
    ticket: str
    sha: str
    remote: str = ""  # the remote it is on; "" = the local branch
    checked_out: bool = False  # here or in another worktree

    @property
    def label(self) -> str:
        return f"{self.remote}/{self.name}" if self.remote else self.name


def ticket_branches(repo: Path, remote: str | None) -> list[TicketBranch]:
    """The local `koi/T-*` branches and those on `remote` (as of the last fetch)."""
    prefixes = {"": "refs/heads/"} | ({remote: f"refs/remotes/{remote}/"} if remote else {})
    found = []
    for where, prefix in prefixes.items():
        out = gitops.git("for-each-ref", "--format=%(refname)%09%(objectname)%09%(worktreepath)", f"{prefix}koi/", cwd=repo)
        for line in out.splitlines():
            ref, sha, *tree = line.split("\t")
            name = ref.removeprefix(prefix)
            if m := BRANCH_RE.match(name):
                found.append(TicketBranch(name, m[1], sha, where, bool(tree and tree[0])))
    return found


def kept_refs(repo: Path, remote: str | None, branches: list[str]) -> list[str]:
    """The refs, local and on `remote`, of the work and the release branch: what is in one of them is not lost."""
    refs = [f"{prefix}{b}" for b in dict.fromkeys(branches)
            for prefix in ("refs/heads/", *([f"refs/remotes/{remote}/"] if remote else []))]
    return [r for r in refs if gitops.ref_exists(repo, r)]


def contained(repo: Path, sha: str, refs: list[str]) -> bool:
    """Every commit of `sha` is in one of `refs`. A squash commit that names the ticket does not count."""
    return any(gitcore.is_ancestor(repo, sha, r) for r in refs)


def delete(repo: Path, b: TicketBranch) -> None:
    """Delete the branch where it is; GitError when git refuses. The remote refuses when somebody pushed since."""
    if b.remote:
        ref = f"refs/heads/{b.name}"
        gitops.git("push", "-q", f"--force-with-lease={ref}:{b.sha}", b.remote, f":{ref}", cwd=repo)
    else:
        gitops.git("branch", "-q", "-D", b.name, cwd=repo)


def gone_worktrees(repo: Path, roots: list[Path]) -> list[tuple[Path, str]]:
    """(folder, commit) of the worktree entries under `roots` whose folder no longer exists; never a locked one."""
    found = []
    own = [r.resolve() for r in roots]
    for block in gitops.git("worktree", "list", "--porcelain", cwd=repo).split("\n\n")[1:]:  # the first is the repo
        info = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines() if line)
        path = Path(info.get("worktree", ""))
        if "locked" not in info and not path.exists() and any(path.resolve().is_relative_to(r) for r in own):
            found.append((path, info.get("HEAD", "")))
    return found


def forget_worktree(repo: Path, path: Path) -> None:
    """`git worktree prune` for this one entry: the plain command would also take entries that are not koi's."""
    gitops.git("worktree", "remove", "--force", str(path), cwd=repo)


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
