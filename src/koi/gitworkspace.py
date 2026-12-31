"""The scratch repo of a run: make it from the host repo, credit its commits, commit what an agent left and
copy its branch back. Also makes sure the work branch exists."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

from koi import coauthor, gitcore


def ensure_work_branch(host: Path, remote: str | None, work: str, release: str) -> None:
    """Make sure the work branch exists. No-op when work == release. Never resets or forces.

    Missing everywhere: create it from the release branch (remote ref preferred) and push it if there is a
    remote. Only on the remote: create the local branch from it.
    """
    if work == release:
        return
    local, remote_ref = f"refs/heads/{work}", f"refs/remotes/{remote}/{work}" if remote else None
    if remote_ref and not gitcore.ref_exists(host, remote_ref):
        try:
            gitcore.git("fetch", "-q", remote, cwd=host)
        except gitcore.GitError:
            pass
    if remote_ref and gitcore.ref_exists(host, remote_ref):
        if not gitcore.ref_exists(host, local):
            gitcore.git("branch", "-q", work, remote_ref, cwd=host)
        return
    if not gitcore.ref_exists(host, local):
        src = gitcore.base_ref(host, remote, release) if remote else f"refs/heads/{release}"
        if not gitcore.ref_exists(host, src):
            raise gitcore.GitError(f"release branch {release!r} does not exist, cannot create {work!r} from it")
        gitcore.git("branch", "-q", work, src, cwd=host)
    if remote:
        gitcore.git("push", "-q", remote, f"{local}:{local}", cwd=host)
        gitcore.git("fetch", "-q", remote, cwd=host)


def set_trailers(ws: Path, lines: list[str] | None) -> None:
    """Make every commit made in ws (commit, merge, conclude) end with these trailer lines.

    Installs a `prepare-commit-msg` hook that runs `git interpret-trailers --if-exists addIfDifferent` per line
    and always exits 0, so a failure never blocks a commit. No lines: the hook is removed. Lines with a
    newline are rejected (ValueError)."""
    hook = ws / ".git" / "hooks" / "prepare-commit-msg"
    lines = [str(l).strip() for l in lines or [] if str(l).strip()]
    if not lines:
        hook.unlink(missing_ok=True)
        return
    if any("\n" in l or "\r" in l for l in lines):
        raise ValueError("trailer lines must be single lines")
    body = ('[ -n "$(tail -c1 "$1")" ] && printf \'\\n\' >> "$1"\n'  # git merge -m leaves no final newline
            + "".join(f'git interpret-trailers --in-place --if-exists addIfDifferent --trailer {shlex.quote(l)} "$1" '
                   ">/dev/null 2>&1 || true\n" for l in lines))
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\n# written by koi: credit the requester\n" + body + "exit 0\n")
    hook.chmod(0o755)


def set_author(ws: Path, author: str | None) -> None:
    """Make commits in ws authored by "Name <email>" (git reads author.name/author.email); the committer stays koi.
    None clears the override."""
    if not author:
        for key in ("author.name", "author.email"):
            gitcore.git("config", "--unset", key, cwd=ws, check=False)
        return
    parsed = coauthor.parse(author)
    if parsed is None:
        raise ValueError(f"invalid author {author!r}")
    gitcore.git("config", "author.name", parsed[0], cwd=ws)
    gitcore.git("config", "author.email", parsed[1], cwd=ws)


def prepare_workspace(host: Path, ws: Path, base: str, branch: str | None,
                      trailers: list[str] | None = None, author: str | None = None, remote: str | None = None) -> str:
    """Create ws as a fresh repo holding the ticket branch (or the base, detached, when branch is None).
    When the host has the branch only as its copy of `remote`, the work goes on from that copy.

    Also stores the base as origin/main inside ws so agents can diff against it. That name is internal and
    agent prompts rely on it, so it stays "origin/main" even when the work branch is e.g. dev. Returns the base sha.
    """
    ws.mkdir(parents=True, exist_ok=True)
    gitcore.git("init", "-q", cwd=ws)
    for key, value in gitcore.AGENT_IDENTITY.items():
        gitcore.git("config", key, value, cwd=ws)
    set_trailers(ws, trailers)
    set_author(ws, author)
    gitcore.git("fetch", "-q", str(host), f"+{base}:refs/remotes/origin/main", cwd=ws)
    base_sha = gitcore.git("rev-parse", "refs/remotes/origin/main", cwd=ws)
    if branch and (ref := gitcore.branch_ref(host, branch, remote)):
        gitcore.git("fetch", "-q", str(host), f"+{ref}:refs/heads/{branch}", cwd=ws)
        gitcore.git("checkout", "-q", branch, cwd=ws)
    elif branch:
        gitcore.git("checkout", "-q", "-b", branch, base_sha, cwd=ws)
    else:
        gitcore.git("checkout", "-q", "--detach", base_sha, cwd=ws)
    return base_sha


def commit_leftovers(ws: Path, message: str) -> bool:
    if not gitcore.git("status", "--porcelain", cwd=ws):
        return False
    gitcore.git("add", "-A", cwd=ws)
    gitcore.git("commit", "-q", "-m", message, cwd=ws)
    return True


def ahead(ws: Path, base: str = "refs/remotes/origin/main") -> int:
    return int(gitcore.git("rev-list", "--count", f"{base}..HEAD", cwd=ws) or 0)


def diff(ws: Path, base: str = "refs/remotes/origin/main") -> str:
    """The run's changes to read. Bytes that are not UTF-8 become U+FFFD; carriage returns stay, else a changed line
    ending would show as two equal lines (`gitcore.git` drops them)."""
    proc = subprocess.run(["git", "diff", f"{base}...HEAD"], cwd=ws, capture_output=True)
    if proc.returncode != 0:
        raise gitcore.GitError(f"git diff {base}...HEAD: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout.decode(errors="replace")


def harvest(host: Path, ws: Path, branch: str) -> str:
    """Copy the agent's branch back into the host repo. Returns the branch head sha."""
    gitcore.git("fetch", "-q", str(ws), f"+refs/heads/{branch}:refs/heads/{branch}", cwd=host)
    return gitcore.git("rev-parse", f"refs/heads/{branch}", cwd=host)
