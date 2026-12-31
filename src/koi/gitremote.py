"""The git remote of the host repo: fetch, push a ticket branch, and GitHub links and pull requests.
Only the coordinator uses it, so agent containers never need GitHub credentials."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from koi import gitcore


def has_remote(host: Path, remote: str) -> bool:
    return remote in gitcore.git("remote", cwd=host, check=False).split()


def fetch_remote(host: Path, remote: str) -> None:
    gitcore.git("fetch", "-q", "--prune", remote, cwd=host)


def push(host: Path, remote: str, branch: str, force_with_lease: bool = True) -> None:
    """Push a ticket branch. `force_with_lease=False` is a plain push that the remote refuses unless it is a
    fast-forward (used by `update_branch`)."""
    ref = gitcore.branch_ref(host, branch, remote) or f"refs/heads/{branch}"  # without a branch git says what is missing
    lease = ["--force-with-lease"] if force_with_lease else []
    gitcore.git("push", "-q", *lease, remote, f"{ref}:refs/heads/{branch}", cwd=host)


def github_slug(host: Path, remote: str) -> str | None:
    url = gitcore.git("remote", "get-url", remote, cwd=host, check=False)
    m = re.search(r"github[\w.-]*[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url)  # github.com or an ssh alias like github-koi
    return m.group(1) if m else None


def opens_prs(host: Path, git: Any) -> bool:
    """Whether finished tickets end as pull requests under these `git` settings; without a token koi gives the link that
    opens one. The one rule for publishing and for what setup says."""
    return bool(git.push and git.open_pr and not git.auto_merge and github_slug(host, git.remote))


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
        raise gitcore.GitError(f"GitHub PR failed ({e.code}): {detail}") from e
    except (OSError, ValueError, KeyError) as e:  # not reachable, or no answer koi can read
        raise gitcore.GitError(f"GitHub PR failed: {e}") from e
