"""Git basics: run git in a folder, the one `GitError`, and questions about refs and trees.
The other git modules build on it (gitworkspace, gitremote, gitmerge, gitops) and it imports none of them."""

from __future__ import annotations

import subprocess
from pathlib import Path

AGENT_IDENTITY = {"user.name": "koi", "user.email": "koi@localhost"}


class GitError(RuntimeError):
    pass


def run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run git for output that is only read or shown: bytes that are not UTF-8 (old files, old commit messages) become
    U+FFFD, and line endings LF. Content that is written back comes from `file_at`."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")


def git(*args: str, cwd: Path, check: bool = True) -> str:
    proc = run(*args, cwd=cwd)
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout.strip()


def file_at(repo: Path, rev: str, path: str) -> bytes | None:
    """The exact bytes of a file at `rev`; None when it is not there."""
    proc = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=repo, capture_output=True)
    return proc.stdout if proc.returncode == 0 else None


def attributes(repo: Path, paths: list[str], *names: str) -> dict[str, dict[str, str]]:
    """The .gitattributes values of each path ("set", "unspecified", "lf", ...). {} when git cannot tell."""
    if not paths:
        return {}
    try:
        p = subprocess.run(["git", "check-attr", "-z", "--stdin", *names], cwd=repo,
                           input="\0".join(paths).encode(errors="replace"), capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return {}
    parts = p.stdout.decode(errors="replace").split("\0") if p.returncode == 0 else []
    out: dict[str, dict[str, str]] = {}
    for path, name, value in zip(parts[0::3], parts[1::3], parts[2::3]):
        out.setdefault(path, {})[name] = value
    return out


def ref_exists(repo: Path, ref: str) -> bool:
    return subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=repo,
                          capture_output=True).returncode == 0


def base_ref(repo: Path, remote: str, branch: str) -> str:
    """The base work starts from: the remote's branch if we have it, else the local branch."""
    remote_ref = f"refs/remotes/{remote}/{branch}"
    return remote_ref if ref_exists(repo, remote_ref) else f"refs/heads/{branch}"


def branch_ref(repo: Path, branch: str, remote: str | None) -> str:
    """Where a branch is: the local ref, else the copy koi knows of the remote, else "". The one answer to
    whether the branch still exists; whoever reads the branch reads this ref."""
    refs = [f"refs/heads/{branch}"] + ([f"refs/remotes/{remote}/{branch}"] if remote else [])
    return next((r for r in refs if ref_exists(repo, r)), "")


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=repo,
                          capture_output=True).returncode == 0


def current_branch(host: Path) -> str:
    return git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=host, check=False)
