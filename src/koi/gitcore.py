"""Git basics: run git in a folder, the one `GitError`, and questions about refs and trees.
The other git modules build on it (gitworkspace, gitremote, gitmerge, gitops) and it imports none of them."""

from __future__ import annotations

import subprocess
from pathlib import Path

AGENT_IDENTITY = {"user.name": "koi", "user.email": "koi@localhost"}


class GitError(RuntimeError):
    pass


def git(*args: str, cwd: Path, check: bool = True) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout.strip()


def ref_exists(repo: Path, ref: str) -> bool:
    return subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=repo,
                          capture_output=True).returncode == 0


def tree_id(cwd: Path, ref: str = "HEAD") -> str:
    """The tree id of `ref` (what the files are, not how they got there); computed by koi, never by an agent."""
    return git("rev-parse", f"{ref}^{{tree}}", cwd=cwd)


def changed_files(cwd: Path, a: str, b: str) -> set[str]:
    """Files that differ between two refs (`git diff --name-only a b`), empty when either is unknown."""
    out = git("diff", "--name-only", a, b, cwd=cwd, check=False)
    return {line for line in out.splitlines() if line}


def base_ref(repo: Path, remote: str, branch: str) -> str:
    """The base work starts from: the remote's branch if we have it, else the local branch."""
    remote_ref = f"refs/remotes/{remote}/{branch}"
    return remote_ref if ref_exists(repo, remote_ref) else f"refs/heads/{branch}"


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=repo,
                          capture_output=True).returncode == 0


def current_branch(host: Path) -> str:
    return git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=host, check=False)
