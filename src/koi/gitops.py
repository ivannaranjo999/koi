"""Git plumbing. The coordinator does all git work that touches the host repo or the remote,
so agent containers never need GitHub credentials.

Callers import this module only. It owns the history questions (tags, merged tickets, unreleased commits) and
`delete_branch`, and re-exports the rest: `gitcore` (run git, refs), `gitworkspace` (the scratch repo of a run),
`gitremote` (fetch, push, pull requests) and `gitmerge` (merges)."""

from __future__ import annotations

from pathlib import Path

from koi.gitcore import (  # noqa: F401  (re-exported)
    AGENT_IDENTITY, GitError, git, ref_exists, tree_id, changed_files, base_ref, is_ancestor,
    current_branch,
)
from koi.gitmerge import (  # noqa: F401  (re-exported)
    merge_in_workspace, branch_base, merge_hotfix, merge_back, merge_many_in_workspace, is_union_file,
    _resolve_union, save_resolution, publish_merge, merge_into_workspace, merge_keep_conflict,
    merge_base, unmerged_files, merging, abort_merge, conclude_merge, advance_local_branch,
    fast_forward_checkout, update_branch, merges_cleanly, is_merged,
)
from koi.gitremote import (  # noqa: F401  (re-exported)
    has_remote, fetch_remote, push, github_slug, compare_url, open_pr,
)
from koi.gitworkspace import (  # noqa: F401  (re-exported)
    ensure_work_branch, set_trailers, set_author, prepare_workspace, commit_leftovers, ahead, diff,
    harvest,
)


def last_tag(repo: Path, ref: str | None = None) -> str | None:
    """The highest `vX.Y.Z` tag (reachable from `ref` when given), or None."""
    from koi.release import latest_tag

    args = ["tag", "--list", "v*"] + (["--merged", ref] if ref else [])
    return latest_tag(git(*args, cwd=repo, check=False).split())


def tag_date(repo: Path, tag: str) -> str | None:
    """ISO date (committer date of the tagged commit), or None."""
    out = git("log", "-1", "--format=%cI", f"refs/tags/{tag}^{{commit}}", cwd=repo, check=False).strip()
    return out or None


def merged_ticket_ids(repo: Path, work: str, since: str | None) -> list[str]:
    """Ticket ids of koi's merge commits (`T-x: ... (merged by koi)`) on `work` since `since`, oldest first."""
    import re

    rng = f"{since}..{work}" if since else work
    out = git("log", "--reverse", "--format=%s", rng, cwd=repo, check=False)
    ids: list[str] = []
    for subject in out.splitlines():
        m = re.match(r"^(T-\d+): .*\(merged by koi\)\s*$", subject)
        if m and m[1] not in ids:
            ids.append(m[1])
    return ids


def unreleased_commits(repo: Path, work: str, release: str) -> list[str]:
    """Subjects of the commits on `work` that `release` (a branch ref or tag) lacks, newest first."""
    out = git("log", "--format=%s", f"{release}..{work}", cwd=repo, check=False)
    return [line for line in out.splitlines() if line.strip()]


def delete_branch(host: Path, branch: str, remote: str | None) -> None:
    if remote and ref_exists(host, f"refs/remotes/{remote}/{branch}"):
        git("push", "-q", remote, "--delete", branch, cwd=host, check=False)
    if current_branch(host) != branch:
        git("branch", "-q", "-D", branch, cwd=host, check=False)
