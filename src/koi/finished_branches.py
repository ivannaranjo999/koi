"""Branches that finished tickets left behind, a step of the daily job `home_cleanup`. No AI.

A `koi/T-*` branch goes when its ticket is done, dropped or split and all its commits are in the work or the release
branch; on the remote only when koi pushed it. One with other commits stays and is listed in `koi doctor`."""
from __future__ import annotations

import datetime as dt
import shlex

from koi import gitclean, gitcore, gitops, gitremote, paths, run_folders
from koi.board import CLOSED, Board
from koi.store import Store

EVENT = "branch_cleanup"
FINISHED = (*CLOSED, "split")  # the parts of a split ticket have branches of their own
_PUSHED = "pushed_branch:"


def note_pushed(store, branch: str) -> None:
    """koi pushed this ticket branch, so koi may delete it on the remote later."""
    store.set(_PUSHED + branch, "1")


def forget_pushed(store, branch: str) -> None:
    """The branch is no longer on the remote: a later push is a new one."""
    store.set(_PUSHED + branch, None)


def was_pushed(store, t) -> bool:
    """Whether this branch already reached the remote, so one that is missing there was deleted."""
    return bool(store.get(_PUSHED + t.meta["branch"]) or t.meta.get("pr"))


def pushed_by_koi(store, t, branch: str) -> bool:
    """koi's note, or for branches from before that note what only a push of koi leaves: its pull request, or the
    compare link in the ticket's "ready to merge" event."""
    if store.get(_PUSHED + branch) or (t.meta.get("pr") and t.meta.get("branch") == branch):
        return True
    return any(f"...{branch}?expand=1" in (e["message"] or "")
               for e in store.events(200, ("ready_to_merge",), t.id))


def _left(cfg, store) -> tuple[list[tuple[gitclean.TicketBranch, bool]], dict, list[str]]:
    """((branch, all its commits are kept elsewhere) of finished tickets, those tickets by id, the refs that keep them).
    A ticket koi cannot read or find is not finished, and a branch an open ticket names stays out."""
    g, repo = cfg.git, cfg.repo
    tickets = Board.for_config(cfg).tickets()
    busy = {r["ticket_id"] for r in store.active_runs()}
    finished = {t.id: t for t in tickets if t.status in FINISHED and t.id not in busy}
    keep = {g.work_branch, g.release_branch} | {t.meta.get("branch") for t in tickets if t.id not in finished}
    remote = g.remote if gitremote.has_remote(repo, g.remote) else None
    refs = gitclean.kept_refs(repo, remote, [g.work_branch, g.release_branch])
    return [(b, gitclean.contained(repo, b.sha, refs)) for b in gitclean.ticket_branches(repo, remote)
            if b.ticket in finished and b.name not in keep], finished, refs


def clean(cfg, deadline: dt.datetime) -> list[str]:
    """Remove them; what was done and what failed, for the job's result. The event keeps every name with its commit."""
    if not (cfg.repo / ".git").exists():
        return []
    store = Store(cfg.db_path)
    try:
        return _clean(cfg, store, deadline)
    finally:
        store.db.close()


def _clean(cfg, store, deadline: dt.datetime) -> list[str]:
    g, repo = cfg.git, cfg.repo
    removed: list[str] = []
    failed: list[str] = []

    def attempt(what: str, sha: str, fn) -> bool:
        try:
            fn()
        except (gitcore.GitError, OSError) as e:
            failed.append(f"could not remove {what}: {' '.join(str(e).split())}")
            return False
        removed.append(f"{what} {sha[:12]}")
        return True

    trees = sum(attempt(f"worktree entry {path}", sha, lambda: gitclean.forget_worktree(repo, path))
                for path, sha in gitclean.gone_worktrees(repo, [paths.home(), cfg.runs_dir]))
    branches, ids = 0, {}
    left, finished, _ = _left(cfg, store) if g.delete_merged_branch else ([], {}, [])
    in_use = {b.name for b, _ in left if b.checked_out}
    for b, merged in left:
        if dt.datetime.now(dt.timezone.utc) >= deadline:
            break  # the rest follows in the next run
        if not merged or b.name in in_use or b.remote and not (g.push and pushed_by_koi(store, finished[b.ticket], b.name)):
            continue
        if attempt(b.label, b.sha, lambda: gitclean.delete(repo, b)):
            branches += 1
            ids[b.ticket] = True
            if b.remote:
                store.set(_PUSHED + b.name, None)
    if removed:
        store.event(EVENT, f"removed {', '.join(removed)}; bring a branch back with `git branch NAME COMMIT`")
    out = []
    if branches:
        names = ", ".join(list(ids)[:5]) + (f" and {len(ids) - 5} more" if len(ids) > 5 else "")
        out.append(f"{branches} merged branch{'' if branches == 1 else 'es'} of {names} removed")
    if trees:
        out.append(f"{trees} stale worktree entr{'y' if trees == 1 else 'ies'} removed")
    return out + failed


def doctor_lines(cfg) -> list[str]:
    """The branches of finished tickets whose commits are nowhere else, each with the command that shows them. Not a
    check: a warning would become a health alert and a ticket, but only a person can say what the work is worth."""
    try:
        if not (cfg.repo / ".git").exists():
            return []
        store = Store(cfg.db_path)
        try:
            left, _, refs = _left(cfg, store)
        finally:
            store.db.close()
        local = {b.name: b.sha for b, _ in left if not b.remote}
        kept = [r.removeprefix("refs/heads/").removeprefix("refs/remotes/") for r in refs]
        rows = []
        for b, merged in left:
            if merged or b.remote and b.name in local and gitcore.is_ancestor(cfg.repo, b.sha, local[b.name]):
                continue
            n = int(gitops.git("rev-list", "--count", b.sha, "--not", *refs, cwd=cfg.repo))
            look = shlex.join(["git", "-C", str(cfg.repo), "log", "--oneline", b.label, "--not", *kept])
            rows += [f"  {b.ticket}: {run_folders.count(n, 'commit')} on {b.label}", f"    {look}"]
    except Exception as e:  # noqa: BLE001 - doctor never fails for this list, but says why it is missing
        return [f"branches of finished tickets: could not be read: {type(e).__name__}"]
    where = " or ".join(dict.fromkeys([cfg.git.work_branch, cfg.git.release_branch]))
    return [f"Finished tickets with commits that are not in {where} (koi keeps these branches):", *rows] if rows else []
