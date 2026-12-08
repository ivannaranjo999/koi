"""Git plumbing. The coordinator does all git work that touches the host repo or the remote,
so agent containers never need GitHub credentials."""

from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.request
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


def base_ref(repo: Path, remote: str, branch: str) -> str:
    """The base work starts from: the remote's branch if we have it, else the local branch."""
    remote_ref = f"refs/remotes/{remote}/{branch}"
    return remote_ref if ref_exists(repo, remote_ref) else f"refs/heads/{branch}"


def prepare_workspace(host: Path, ws: Path, base: str, branch: str | None) -> str:
    """Create ws as a fresh repo holding the ticket branch (or the base, detached, when branch is None).

    Also stores the base as origin/main inside ws so agents can diff against it. Returns the base sha.
    """
    ws.mkdir(parents=True, exist_ok=True)
    git("init", "-q", cwd=ws)
    for key, value in AGENT_IDENTITY.items():
        git("config", key, value, cwd=ws)
    git("fetch", "-q", str(host), f"+{base}:refs/remotes/origin/main", cwd=ws)
    base_sha = git("rev-parse", "refs/remotes/origin/main", cwd=ws)
    if branch and ref_exists(host, f"refs/heads/{branch}"):
        git("fetch", "-q", str(host), f"+refs/heads/{branch}:refs/heads/{branch}", cwd=ws)
        git("checkout", "-q", branch, cwd=ws)
    elif branch:
        git("checkout", "-q", "-b", branch, base_sha, cwd=ws)
    else:
        git("checkout", "-q", "--detach", base_sha, cwd=ws)
    return base_sha


def commit_leftovers(ws: Path, message: str) -> bool:
    if not git("status", "--porcelain", cwd=ws):
        return False
    git("add", "-A", cwd=ws)
    git("commit", "-q", "-m", message, cwd=ws)
    return True


def ahead(ws: Path, base: str = "refs/remotes/origin/main") -> int:
    return int(git("rev-list", "--count", f"{base}..HEAD", cwd=ws) or 0)


def diff(ws: Path, base: str = "refs/remotes/origin/main") -> str:
    return git("diff", f"{base}...HEAD", cwd=ws)


def harvest(host: Path, ws: Path, branch: str) -> str:
    """Copy the agent's branch back into the host repo. Returns the branch head sha."""
    git("fetch", "-q", str(ws), f"+refs/heads/{branch}:refs/heads/{branch}", cwd=host)
    return git("rev-parse", f"refs/heads/{branch}", cwd=host)


def has_remote(host: Path, remote: str) -> bool:
    return remote in git("remote", cwd=host, check=False).split()


def fetch_remote(host: Path, remote: str) -> None:
    git("fetch", "-q", "--prune", remote, cwd=host)


def push(host: Path, remote: str, branch: str) -> None:
    git("push", "-q", "--force-with-lease", remote, f"refs/heads/{branch}:refs/heads/{branch}", cwd=host)


def is_merged(host: Path, branch: str, base: str, ticket_id: str) -> bool:
    """True if the branch is in base (merge / rebase) or a squash commit names the ticket."""
    if ref_exists(host, f"refs/heads/{branch}") and subprocess.run(
        ["git", "merge-base", "--is-ancestor", f"refs/heads/{branch}", base], cwd=host, capture_output=True
    ).returncode == 0:
        return True
    log = git("log", "--format=%s", "-n", "300", base, cwd=host, check=False)
    return any(re.match(rf"^\[?{re.escape(ticket_id)}\b", line) for line in log.splitlines())


def github_slug(host: Path, remote: str) -> str | None:
    url = git("remote", "get-url", remote, cwd=host, check=False)
    m = re.search(r"github[\w.-]*[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url)  # github.com or an ssh alias like github-koi
    return m.group(1) if m else None


def compare_url(slug: str, base: str, branch: str) -> str:
    return f"https://github.com/{slug}/compare/{base}...{branch}?expand=1"


def open_pr(slug: str, token: str, base: str, branch: str, title: str, body: str) -> str:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{slug}/pulls",
        data=json.dumps({"title": title, "head": branch, "base": base, "body": body}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "koi",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)["html_url"]
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise GitError(f"GitHub PR failed ({e.code}): {detail}") from e
