"""Git plumbing. The coordinator does all git work that touches the host repo or the remote,
so agent containers never need GitHub credentials."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from koi import coauthor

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


def ensure_work_branch(host: Path, remote: str | None, work: str, release: str) -> None:
    """Make sure the work branch exists. No-op when work == release. Never resets or forces.

    Missing everywhere: create it from the release branch (remote ref preferred) and push it if there is a
    remote. Only on the remote: create the local branch from it.
    """
    if work == release:
        return
    local, remote_ref = f"refs/heads/{work}", f"refs/remotes/{remote}/{work}" if remote else None
    if remote_ref and not ref_exists(host, remote_ref):
        try:
            git("fetch", "-q", remote, cwd=host)
        except GitError:
            pass
    if remote_ref and ref_exists(host, remote_ref):
        if not ref_exists(host, local):
            git("branch", "-q", work, remote_ref, cwd=host)
        return
    if not ref_exists(host, local):
        src = base_ref(host, remote, release) if remote else f"refs/heads/{release}"
        if not ref_exists(host, src):
            raise GitError(f"release branch {release!r} does not exist, cannot create {work!r} from it")
        git("branch", "-q", work, src, cwd=host)
    if remote:
        git("push", "-q", remote, f"{local}:{local}", cwd=host)
        git("fetch", "-q", remote, cwd=host)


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
            git("config", "--unset", key, cwd=ws, check=False)
        return
    parsed = coauthor.parse(author)
    if parsed is None:
        raise ValueError(f"invalid author {author!r}")
    git("config", "author.name", parsed[0], cwd=ws)
    git("config", "author.email", parsed[1], cwd=ws)


def prepare_workspace(host: Path, ws: Path, base: str, branch: str | None,
                      trailers: list[str] | None = None, author: str | None = None) -> str:
    """Create ws as a fresh repo holding the ticket branch (or the base, detached, when branch is None).

    Also stores the base as origin/main inside ws so agents can diff against it. That name is internal and
    agent prompts rely on it, so it stays "origin/main" even when the work branch is e.g. dev. Returns the base sha.
    """
    ws.mkdir(parents=True, exist_ok=True)
    git("init", "-q", cwd=ws)
    for key, value in AGENT_IDENTITY.items():
        git("config", key, value, cwd=ws)
    set_trailers(ws, trailers)
    set_author(ws, author)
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


def merge_in_workspace(host: Path, ws: Path, base: str, branch: str, message: str,
                       trailers: list[str] | None = None, author: str | None = None) -> tuple[bool, str]:
    """Check out `base` in a fresh ws and merge the branch with a merge commit.

    Returns (True, merged sha) or (False, conflicting file list). The host repo is not touched.
    """
    prepare_workspace(host, ws, base, None, trailers, author)
    git("fetch", "-q", str(host), f"+refs/heads/{branch}:refs/heads/{branch}", cwd=ws)
    return merge_into_workspace(ws, branch, message)


def branch_base(git_cfg, hotfix: bool = False) -> str:
    """Branch a ticket starts from: the release branch for a hotfix, else the work branch (`git_cfg` = `cfg.git`)."""
    return git_cfg.release_branch if hotfix else git_cfg.work_branch


def merge_hotfix(host: Path, ws: Path, release_branch: str, branch: str, message: str,
                 trailers: list[str] | None = None, author: str | None = None) -> tuple[bool, str]:
    """Merge a hotfix branch into the release branch in ws. (True, sha) or (False, conflicting files)."""
    return merge_in_workspace(host, ws, f"refs/heads/{release_branch}", branch, message, trailers, author)


def merge_back(host: Path, ws: Path, release_branch: str, dev_branch: str, message: str | None = None,
               trailers: list[str] | None = None, author: str | None = None) -> tuple[bool, str]:
    """Merge the release branch into the work branch in ws so a hotfix reaches dev.

    (True, sha) or (False, conflict message); a conflict is aborted, never left half-merged. Nothing is
    published or pushed; the caller advances the branch."""
    message = message or f"Merge {release_branch} back into {dev_branch}"
    prepare_workspace(host, ws, f"refs/heads/{dev_branch}", None, trailers, author)
    git("fetch", "-q", str(host), f"+refs/heads/{release_branch}:refs/heads/{release_branch}", cwd=ws)
    ok, info = merge_into_workspace(ws, release_branch, message)
    if not ok:
        return False, f"merging {release_branch} into {dev_branch} conflicts: {info}"
    return True, info


def merge_many_in_workspace(host: Path, ws: Path, base: str,
                            branches: list[tuple]) -> tuple[bool, str, int]:
    """Merge several (branch, message[, trailers[, author]]) tuples in order onto `base` in one fresh ws, one merge commit each.

    Returns (True, final sha, len(branches)) or (False, conflicting files, index of the branch that conflicted).
    The host repo is not touched."""
    if not branches:
        raise GitError("nothing to merge")
    branch, message, *rest = branches[0]
    ok, info = merge_in_workspace(host, ws, base, branch, message, *(rest + [None, None])[:2])
    if not ok:
        return False, info, 0
    for i, (branch, message, *rest) in enumerate(branches[1:], start=1):
        set_trailers(ws, rest[0] if rest else None)
        set_author(ws, rest[1] if len(rest) > 1 else None)
        git("fetch", "-q", str(host), f"+refs/heads/{branch}:refs/heads/{branch}", cwd=ws)
        ok, info = merge_into_workspace(ws, branch, message)
        if not ok:
            return False, info, i
    return True, info, len(branches)


def is_union_file(cwd: Path, path: str) -> bool:
    """True for CHANGELOG.md and for files whose `merge` attribute is `union`."""
    if path == "CHANGELOG.md":
        return True
    out = git("check-attr", "merge", "--", path, cwd=cwd, check=False)
    return out.rsplit(":", 1)[-1].strip() == "union"


def _resolve_union(ws: Path, files: list[str]) -> bool:
    """Resolve a conflicted merge in `ws` by keeping both sides' lines, but only if every conflicted
    file is a union file with content on both sides. Returns False (nothing changed) otherwise."""
    if not all(is_union_file(ws, f) for f in files):
        return False
    stages = {}
    for f in files:
        ls = git("ls-files", "-u", "--", f, cwd=ws, check=False)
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
        git("add", "--", f, cwd=ws)
    return True


def publish_merge(host: Path, ws: Path, sha: str, remote: str | None, base_branch: str) -> None:
    """Bring the merge commit into the host repo and push it to the remote's base branch (never forced)."""
    git("fetch", "-q", str(ws), f"+{sha}:refs/koi/merge", cwd=host)
    if remote:
        git("push", "-q", remote, f"refs/koi/merge:refs/heads/{base_branch}", cwd=host)
        git("fetch", "-q", remote, cwd=host)
    elif current_branch(host) != base_branch:
        previous = git("rev-parse", f"refs/heads/{base_branch}", cwd=host)
        git("update-ref", f"refs/heads/{base_branch}", sha, previous, cwd=host)  # fails if it moved meanwhile
    elif not git("status", "--porcelain", "--untracked-files=no", cwd=host):
        git("merge", "-q", "--ff-only", "refs/koi/merge", cwd=host)  # local-only repo: fast-forward the checkout
    else:
        raise GitError(f"{base_branch} is checked out in {host} with local changes and there is no remote: "
                       f"merge it yourself (git merge --ff-only {sha})")
    git("update-ref", "-d", "refs/koi/merge", cwd=host, check=False)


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


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=repo,
                          capture_output=True).returncode == 0


def merge_into_workspace(ws: Path, ref: str, message: str) -> tuple[bool, str]:
    """Merge `ref` into the checked-out ws (merge commit). Union files are resolved; otherwise abort.

    Returns (True, sha) or (False, conflicting files)."""
    proc = subprocess.run(["git", "merge", "--no-ff", "-m", message, ref], cwd=ws, capture_output=True, text=True)
    if proc.returncode == 0:
        return True, git("rev-parse", "HEAD", cwd=ws)
    files = git("diff", "--name-only", "--diff-filter=U", cwd=ws, check=False)
    if files and _resolve_union(ws, files.splitlines()):
        git("-c", "core.editor=true", "commit", "--no-edit", "--cleanup=strip", "-q", cwd=ws)
        return True, git("rev-parse", "HEAD", cwd=ws)
    git("merge", "--abort", cwd=ws, check=False)
    return False, files or proc.stdout.strip() or proc.stderr.strip()


def merge_keep_conflict(ws: Path, ref: str, message: str) -> tuple[bool, str | list[str]]:
    """Merge `ref` into the checked-out ws (merge commit, diff3 markers) and leave a conflict IN PLACE.

    Returns (True, merged sha) or (False, conflicted files); the ws then stays mid-merge so the conflict
    rules (`conflicts.py`) or the resolver agent can act on it. A failure that is not a content conflict
    (e.g. untracked files in the way) aborts the merge and raises GitError."""
    proc = subprocess.run(["git", "-c", "merge.conflictStyle=diff3", "merge", "--no-ff", "-m", message, ref],
                          cwd=ws, capture_output=True, text=True)
    if proc.returncode == 0:
        return True, git("rev-parse", "HEAD", cwd=ws)
    files = unmerged_files(ws)
    if not files:
        git("merge", "--abort", cwd=ws, check=False)
        raise GitError(f"git merge {ref}: {proc.stderr.strip() or proc.stdout.strip()}")
    return False, files


def enable_rerere(ws: Path, cache: Path) -> None:
    """Turn on git rerere in ws and seed its rr-cache from the project cache dir (a COPY: the resolver commits
    inside a container where a host path would not exist)."""
    git("config", "rerere.enabled", "true", cwd=ws)
    git("config", "rerere.autoupdate", "true", cwd=ws)
    if cache.is_dir():
        shutil.copytree(cache, ws / ".git" / "rr-cache", dirs_exist_ok=True)


def save_rerere(ws: Path, cache: Path) -> None:
    """Copy the resolutions recorded in ws into the project cache dir (only call for tested merges)."""
    src = ws / ".git" / "rr-cache"
    if src.is_dir():
        cache.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, cache, dirs_exist_ok=True)


def _has_markers(ws: Path, path: str) -> bool:
    try:
        text = (ws / path).read_text(errors="replace")
    except OSError:
        return False
    return any(line.startswith(("<<<<<<< ", ">>>>>>> ")) for line in text.splitlines())


def merge_with_memory(ws: Path, ref: str, message: str) -> tuple[bool, str | list[str], list[str]]:
    """Like `merge_keep_conflict`, but a conflict that git rerere fully replays from memory is concluded.

    Returns (True, sha, replayed files) (replayed is empty for a clean merge), or (False, conflicted files, []).
    A partial replay (some files still conflicted) returns (False, remaining files, [])."""
    proc = subprocess.run(["git", "-c", "merge.conflictStyle=diff3", "merge", "--no-ff", "-m", message, ref],
                          cwd=ws, capture_output=True, text=True)
    if proc.returncode == 0:
        return True, git("rev-parse", "HEAD", cwd=ws), []
    files = unmerged_files(ws)
    if files:
        return False, files, []
    if merging(ws) and not git("rerere", "remaining", cwd=ws, check=False).strip():
        replayed = re.findall(r"(?:Resolved|Staged) '(.+?)' using previous resolution", proc.stdout + proc.stderr)
        if not any(_has_markers(ws, f) for f in replayed):
            return True, conclude_merge(ws), replayed or ["(unknown)"]
    git("merge", "--abort", cwd=ws, check=False)
    raise GitError(f"git merge {ref}: {proc.stderr.strip() or proc.stdout.strip()}")


def merge_base(ws: Path, a: str, b: str) -> str:
    """The best common ancestor of two commits in ws (what a merge commit was built on)."""
    return git("merge-base", a, b, cwd=ws).strip()


def unmerged_files(ws: Path) -> list[str]:
    """Files still conflicted in the ws index."""
    return [f for f in git("diff", "--name-only", "--diff-filter=U", cwd=ws, check=False).splitlines() if f]


def merging(ws: Path) -> bool:
    """True while the ws is in the middle of a merge (MERGE_HEAD exists)."""
    return ref_exists(ws, "MERGE_HEAD")


def abort_merge(ws: Path) -> None:
    git("merge", "--abort", cwd=ws, check=False)


def conclude_merge(ws: Path) -> str:
    """Commit a merge whose conflicts are all resolved and staged. Returns the merge sha."""
    git("-c", "core.editor=true", "commit", "--no-edit", "--cleanup=strip", "-q", cwd=ws)
    return git("rev-parse", "HEAD", cwd=ws)


def advance_local_branch(host: Path, branch: str, ref: str) -> None:
    """Move a local branch to `ref` without a remote, only forward and never forced.

    Not checked out: update-ref with the old value (fails if it moved meanwhile). Checked out with a clean
    tree: fast-forward the checkout. Checked out with local changes: GitError."""
    sha = git("rev-parse", f"{ref}^{{commit}}", cwd=host)
    if not ref_exists(host, f"refs/heads/{branch}"):
        git("update-ref", f"refs/heads/{branch}", sha, "", cwd=host)
        return
    previous = git("rev-parse", f"refs/heads/{branch}", cwd=host)
    if previous == sha:
        return
    if not is_ancestor(host, previous, sha):
        raise GitError(f"{branch} is not an ancestor of {sha[:12]}: refusing to move it (no force)")
    if current_branch(host) != branch:
        git("update-ref", f"refs/heads/{branch}", sha, previous, cwd=host)
    elif not git("status", "--porcelain", "--untracked-files=no", cwd=host):
        git("merge", "-q", "--ff-only", sha, cwd=host)
    else:
        raise GitError(f"{branch} is checked out in {host} with local changes and there is no remote: "
                       f"move it yourself (git merge --ff-only {sha})")


def current_branch(host: Path) -> str:
    return git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=host, check=False)


def fast_forward_checkout(host: Path, remote: str, base_branch: str) -> bool:
    """If the host has the base branch checked out with no local changes, fast-forward it. Never forces."""
    if current_branch(host) != base_branch or git("status", "--porcelain", "--untracked-files=no", cwd=host):
        return False
    proc = subprocess.run(["git", "merge", "-q", "--ff-only", f"refs/remotes/{remote}/{base_branch}"],
                          cwd=host, capture_output=True, text=True)
    return proc.returncode == 0


def delete_branch(host: Path, branch: str, remote: str | None) -> None:
    if remote and ref_exists(host, f"refs/remotes/{remote}/{branch}"):
        git("push", "-q", remote, "--delete", branch, cwd=host, check=False)
    if current_branch(host) != branch:
        git("branch", "-q", "-D", branch, cwd=host, check=False)


def has_remote(host: Path, remote: str) -> bool:
    return remote in git("remote", cwd=host, check=False).split()


def fetch_remote(host: Path, remote: str) -> None:
    git("fetch", "-q", "--prune", remote, cwd=host)


def push(host: Path, remote: str, branch: str, force_with_lease: bool = True) -> None:
    """Push a ticket branch. `force_with_lease=False` is a plain push that the remote refuses unless it is a
    fast-forward (used by `update_branch`)."""
    lease = ["--force-with-lease"] if force_with_lease else []
    git("push", "-q", *lease, remote, f"refs/heads/{branch}:refs/heads/{branch}", cwd=host)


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
    if not ref_exists(host, ref):
        raise GitError(f"branch {branch} does not exist")
    head = git("rev-parse", ref, cwd=host)
    if is_ancestor(host, base, ref):
        return "uptodate", head
    prepare_workspace(host, ws, base, branch)
    if is_ancestor(ws, "HEAD", "refs/remotes/origin/main"):
        new = git("rev-parse", "refs/remotes/origin/main", cwd=ws)  # no own commits: fast-forward
    else:
        ok, info = merge_into_workspace(ws, "refs/remotes/origin/main", message)
        if not ok:
            return "conflict", info
        new = info
    git("fetch", "-q", str(ws), f"+{new}:refs/koi/update", cwd=host)
    try:
        if git("rev-parse", ref, cwd=host) != head:
            raise GitError(f"{branch} moved while it was being updated")
        advance_local_branch(host, branch, "refs/koi/update")
    finally:
        git("update-ref", "-d", "refs/koi/update", cwd=host, check=False)
    if remote and ref_exists(host, f"refs/remotes/{remote}/{branch}"):
        push(host, remote, branch, force_with_lease=False)
    return "clean", new


def merges_cleanly(host: Path, branch: str, base: str) -> bool | None:
    """True if the branch merges into base without conflicts, False if not, None if unknown (git < 2.38)."""
    proc = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", f"refs/heads/{branch}", base],
                          cwd=host, capture_output=True, text=True)
    if proc.returncode == 1:
        # conflicts only in CHANGELOG.md / union files are resolved by the coordinator itself
        names = [n for n in proc.stdout.splitlines()[1:] if n.strip()]
        return bool(names) and all(is_union_file(host, n) for n in names)
    return {0: True}.get(proc.returncode)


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


_SHA = re.compile(r"[0-9a-fA-F]{7,40}")


def log(repo: Path, limit: int = 100) -> list[dict]:
    """Newest commits across all refs, read-only. Empty list for a repo without commits."""
    out = git("log", "--all", "--date-order", "-n", str(int(limit)),
              "--format=%H%x1f%h%x1f%an%x1f%aI%x1f%D%x1f%s%x1e", cwd=repo, check=False)
    commits = []
    for rec in out.split("\x1e"):
        parts = rec.strip("\n").split("\x1f")
        if len(parts) != 6:
            continue
        sha, short, author, ts, refs, subject = parts
        commits.append({"sha": sha, "short": short, "author": author, "ts": ts,
                        "refs": [r.strip() for r in refs.split(",") if r.strip()], "subject": subject})
    return commits


def show(repo: Path, sha: str) -> dict:
    """One commit: message, author, date and the changed-files stat (no diff)."""
    if not _SHA.fullmatch(sha):
        raise ValueError("not a commit id")
    out = git("show", "--stat", "--format=%H%x1f%h%x1f%an%x1f%aI%x1f%D%x1f%B%x1e", sha, cwd=repo)
    head, _, stat = out.partition("\x1e")
    parts = head.split("\x1f", 5)
    if len(parts) != 6:
        raise GitError("unexpected git output")
    full, short, author, ts, refs, message = parts
    return {"sha": full, "short": short, "author": author, "ts": ts,
            "refs": [r.strip() for r in refs.split(",") if r.strip()],
            "message": message.strip(), "stat": stat.strip()}


def refs_fingerprint(repo: Path) -> str:
    """Cheap change detector: every ref with its sha (includes HEAD's branch). Empty if git fails."""
    return git("for-each-ref", cwd=repo, check=False) + "\n" + git("rev-parse", "--verify", "--quiet", "HEAD", cwd=repo, check=False)


def snapshot(repo: Path, work: str, release: str, limit: int = 100, details: int = 0) -> dict:
    """Read-only view of the repo for the History tab: commits, tags, branch heads, ahead/behind.

    `details` > 0 also embeds show() for the newest N commits (the dashboard cannot run git itself)."""
    commits = log(repo, limit)
    refs = git("for-each-ref", "--format=%(refname) %(objectname)", cwd=repo, check=False)
    tags, branches = [], []
    for line in refs.splitlines():
        name, _, sha = line.partition(" ")
        if name.startswith("refs/tags/"):
            tags.append({"name": name[10:], "sha": sha})
        elif name.startswith("refs/heads/"):
            branches.append({"name": name[11:], "sha": sha})
        elif name.startswith("refs/remotes/") and not name.endswith("/HEAD"):
            branches.append({"name": name[13:], "sha": sha})
    ahead = behind = None
    if work != release and ref_exists(repo, work) and ref_exists(repo, release):
        out = git("rev-list", "--left-right", "--count", f"{release}...{work}", cwd=repo, check=False).split()
        if len(out) == 2:
            behind, ahead = int(out[0]), int(out[1])
    det = {}
    for c in commits[:details]:
        try:
            det[c["sha"]] = show(repo, c["sha"])
        except (GitError, ValueError):
            pass
    return {"head": commits[0]["sha"] if commits else None, "commits": commits, "tags": tags,
            "branches": branches, "work": {"branch": work, "release": release, "ahead": ahead, "behind": behind},
            "inflight": [b for b in branches if b["name"].startswith("koi/")], "details": det}
