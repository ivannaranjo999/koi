"""Integrate-early and in-flight refresh of Engine: merge work into other branches, sync, conflicts."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import time
from pathlib import Path

from koi import gitclean, gitops, merge_queue, routines
from koi.board import BrokenTicketError, Ticket
from koi.engine_parts.common import integrate_statuses


class IntegrateMixin:
    # ------------------------------------------------------ integrate early
    def integrate_early(self, merged_ids: list[str] | None = None, only: list[str] | None = None,
                        wait: bool = True) -> dict[str, str]:
        """Merge the work branch INTO every other in-flight ticket branch (no AI, never forced, never rebased).

        Tickets with a running agent (their workspace owns the branch) or a running full check are skipped and
        remembered in the `integrate_pending` state key; `finish_run` / `_finish_check` retry them when their run ends. `only` limits the pass
        to those ticket ids. With `wait=False` the git work goes to the background pool (`refresh:<id>`,
        `poll_background` applies it) and a ticket's result is "queued" (or "busy"/"running" as below).
        Returns {ticket id: "clean" | "conflict" | "uptodate" | "busy" | "error" | "queued"}."""
        g, repo = self.cfg.git, self.cfg.repo
        if not g.integrate_early:
            return {}
        skip = set(merged_ids or [])
        busy = {r["ticket_id"] for r in self.store.active_runs()}
        pending = set(json.loads(self.store.get("integrate_pending") or "[]"))
        remote = g.remote if gitops.has_remote(repo, g.remote) else None
        base = gitops.base_ref(repo, g.remote, g.work_branch)
        results: dict[str, str] = {}
        for t in self.board.tickets():
            branch = t.meta.get("branch")
            if (t.id in skip or (only is not None and t.id not in only) or t.status not in integrate_statuses(self.cfg.workflow)
                    or self._hotfix_lane(t) or not branch or not gitops.ref_exists(repo, f"refs/heads/{branch}")):
                if only is not None and t.id in only:
                    pending.discard(t.id)
                continue
            if t.id in busy or t.id in self._checks:  # a running check keeps its tip
                pending.add(t.id)
                results[t.id] = "busy"
                continue
            if t.id in self._refreshing:  # one refresh per ticket at a time
                results[t.id] = "queued"
                continue
            if not wait:
                pending.discard(t.id)
                results[t.id] = "queued" if self._submit_refresh(t, branch, base, remote if g.push else None) else "error"
                continue
            pending.discard(t.id)
            results[t.id] = self._integrate_one(t, branch, base, remote if g.push else None)
        self.store.set("integrate_pending", json.dumps(sorted(pending)) if pending else None)
        return results

    def refresh_inflight(self, wait: bool = True) -> dict[str, str]:
        """Idle job (called by the idle-jobs runner, T-145): fetch, then merge the work branch into every
        in-flight ticket branch. No AI, no rebase, no force; conflicts only set `conflict_with_base`."""
        if not self.cfg.git.integrate_early:
            return {}
        if wait:
            self._startup_refreshed = True  # this pass is the refresh; no second one in the background
        t0 = time.monotonic()
        try:
            self.sync_remote(force=True)
            res = self.integrate_early(wait=wait)
        except Exception as e:
            routines.report(self, "branch_refresh", False, f"refresh failed: {e}")
            raise
        routines.report(self, "branch_refresh", True, f"{len(res)} branches refreshed", time.monotonic() - t0)
        return res

    def git_cleanup(self, dry_run: bool = False) -> dict:
        """Idle job (called by the idle-jobs runner, T-145): delete merged koi/T-* branches, prune, gc."""
        g, repo = self.cfg.git, self.cfg.repo
        open_ids = {t.id for t in self.board.tickets() if t.status not in ("done", "dropped")}
        active = self.store.active_runs()
        busy = {Path(r["workdir"]) for r in active if "workdir" in r.keys() and r["workdir"]}
        res = gitclean.cleanup(
            repo, g.remote, gitops.base_ref(repo, g.remote, g.work_branch),
            {g.work_branch, g.release_branch, g.base_branch}, self.cfg.runs_dir,
            open_ids | {r["ticket_id"] for r in active}, busy, push=g.push, dry_run=dry_run)
        self.store.event("git_cleanup", f"branches={res['branches']} dirs={res['dirs']} errors={len(res['errors'])}")
        if res["errors"]:
            self.notify("git cleanup problems: " + "; ".join(res["errors"][:3]), kind="error", push=False)
        return res

    def _integrate_git(self, t_id: str, branch: str, base: str) -> tuple[str, str]:
        """The git work of a refresh (safe off the engine thread): merge `base` into `branch` in a scratch ws."""
        g, repo = self.cfg.git, self.cfg.repo
        ws = self.cfg.runs_dir / f"integrate-{t_id}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            return gitops.update_branch(repo, ws, branch, base,
                                        f"{t_id}: merge {g.work_branch} into {branch} (koi integrate early)")
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def _submit_refresh(self, t: Ticket, branch: str, base: str, remote: str | None) -> bool:
        self._refreshing[t.id] = {"branch": branch, "remote": remote}
        if not self.background.submit(f"refresh:{t.id}", lambda: self._integrate_git(t.id, branch, base),
                                      label="branch refresh", ticket_id=t.id):
            self._refreshing.pop(t.id, None)
            return False
        return True

    def _finish_refresh(self, fin) -> None:
        ctx = self._refreshing.pop(fin.ticket_id or "", None)
        if ctx is None:  # cancelled by shutdown
            return
        try:
            t = self.board.get(fin.ticket_id)
            if fin.error is not None:
                if isinstance(fin.error, gitops.GitError):
                    self.store.event("integrate_error",
                                     f"could not update {ctx['branch']} with {self.cfg.git.work_branch}: {fin.error}", t.id)
                    return
                raise fin.error
            status, info = fin.result
            self._integrate_apply(t, ctx["branch"], ctx["remote"], status, info)
        except (KeyError, BrokenTicketError):
            pass
        except Exception as e:  # noqa: BLE001 - a refresh never stops the loop
            self.store.event("integrate_error", f"updating the branch failed: {e}", fin.ticket_id)

    def _integrate_one(self, t: Ticket, branch: str, base: str, remote: str | None) -> str:
        try:
            status, info = self._integrate_git(t.id, branch, base)
        except gitops.GitError as e:
            self.store.event("integrate_error", f"could not update {branch} with {self.cfg.git.work_branch}: {e}", t.id)
            return "error"
        return self._integrate_apply(t, branch, remote, status, info)

    def _integrate_apply(self, t: Ticket, branch: str, remote: str | None, status: str, info: str) -> str:
        """Record a refresh result: board update, handoff, push (engine thread)."""
        g, repo = self.cfg.git, self.cfg.repo
        if status == "conflict":
            files = ", ".join(info.split())
            if not t.meta.get("conflict_with_base"):
                self.board.update(t.id, conflict_with_base=True,
                                  log=f"branch conflicts with {g.work_branch} ({files}); left unchanged")
                self.store.event("integrate_conflict", f"{branch} conflicts with {g.work_branch}: {files}", t.id)
            return status
        changes = {"conflict_with_base": False} if t.meta.get("conflict_with_base") else {}
        if status == "uptodate":
            if changes:
                self.board.update(t.id, **changes)
            return status
        self.board.update(t.id, integrated=info[:12], **changes,
                          log=f"branch updated with {g.work_branch} ({info[:12]})")
        self.board.add_handoff(t.id, "coordinator", (
            f"# {t.id} · coordinator\n## Branch updated\nkoi merged the latest {g.work_branch} into {branch} "
            f"({info[:12]}) so you work on fresh code. Your checkout already contains it; nothing to do. "
            "The ticket status did not change.\n"))
        self.store.event("integrated", f"{branch} updated with {g.work_branch} ({info[:12]})", t.id)
        if remote and gitops.ref_exists(repo, f"refs/remotes/{remote}/{branch}"):
            try:
                gitops.push(repo, remote, branch, force_with_lease=False)
            except gitops.GitError as e:
                self.store.event("integrate_error", f"push of updated {branch} failed: {e}", t.id)
        return status

    def _merge_order(self, base: str) -> list[Ticket]:
        """Ready tickets in the order they are merged: bugs/hotfixes, then clean merges, then conflicted ones
        (`merge_queue.sort_key` within each group), so one conflict waiting for the resolver starves nobody."""
        ready = [t for t in self.board.tickets() if t.status == "ready_to_merge" and t.meta.get("branch")]
        for gone in set(self._parked_merge) - {t.id for t in ready}:
            self._unpark_merge(gone)
        if len(ready) < 2:
            return ready

        def rank(t: Ticket) -> tuple:
            spent = self._resolver_budget_spent(t.id)
            conflicted = not spent and (
                t.id in self._parked_merge
                or gitops.merges_cleanly(self.cfg.repo, t.meta["branch"], self._base_ref(t)) is False)
            return merge_queue.merge_rank(t, self._hotfix_lane(t), conflicted, spent)
        ordered = sorted(ready, key=rank)
        for a, b, _ in self._pingpong_pairs():  # land ping-pong pairs back-to-back (T-308)
            ids = [t.id for t in ordered]
            if a in ids and b in ids:
                i, j = sorted((ids.index(a), ids.index(b)))
                ordered.insert(i + 1, ordered.pop(j))
        return ordered

    def sync_remote(self, force: bool = False) -> None:
        now = dt.datetime.now(dt.timezone.utc)
        ready = {t.id for t in self.board.tickets() if t.status == "ready_to_merge"}
        changed, self._ready_seen = ready != self._ready_seen, ready  # one arrived or landed: look now
        if not force and not changed and now - self._last_remote_sync < dt.timedelta(minutes=self.cfg.limits.remote_sync_minutes):
            return
        self._last_remote_sync = now
        g = self.cfg.git
        if gitops.has_remote(self.cfg.repo, g.remote):
            try:
                gitops.fetch_remote(self.cfg.repo, g.remote)
            except gitops.GitError as e:
                self.store.event("error", f"fetch failed: {e}")
        base = gitops.base_ref(self.cfg.repo, g.remote, g.work_branch)
        remote_ok = gitops.has_remote(self.cfg.repo, g.remote)
        for t in self._merge_order(base):
            if t.status == "ready_to_merge" and t.meta.get("branch"):
                try:
                    t = self.board.get(t.id)  # a group merge earlier in this loop may have finished it
                except (KeyError, BrokenTicketError):
                    continue
                if t.status != "ready_to_merge" or not t.meta.get("branch"):
                    continue
                branch = t.meta["branch"]
                if gitops.is_merged(self.cfg.repo, branch, self._base_ref(t), t.id):
                    self._judge_merged(t.id)
                    self._unpark_merge(t.id)
                    self.board.update(t.id, status="done", log="merged")
                    if (why := self._blocking_why(t.id)):
                        self._needs_human(self.board.get(t.id), why, return_to="done")
                    self.notify(f"{t.id} “{t.title}” merged ✔", t.id, kind="done", push=False)
                    if not self._hotfix_lane(t):  # a hotfix is released on its own, not with the next release
                        self._note_unreleased(t.id)
                    self.apply_brain(t)
                elif self.ship_state(t)[1]:
                    continue  # waits for its ships_with partners
                elif g.auto_merge:
                    if t.id in self._parked_merge and self._resolver_blocker():
                        continue  # still waiting for the resolver: the others go first
                    self.merge(t)
                    if (self._merges and t.id not in self._merges and self.cfg.limits.conflict_resolver
                            and not self._hotfix_lane(t)
                            and gitops.merges_cleanly(self.cfg.repo, branch, base) is False):
                        self._park_merge(t, "another merge is being tested")  # keeps the next free slot for it
                elif g.push and remote_ok and not gitops.ref_exists(self.cfg.repo, f"refs/remotes/{g.remote}/{branch}"):
                    self.publish(t)  # an earlier push failed (e.g. no access yet): try again
        self._check_conflicts(base)
        if not self._startup_refreshed:  # after a restart: bring the in-flight branches up to date, in the background
            self._startup_refreshed = True
            try:
                res = self.integrate_early(wait=False)
                routines.report(self, "branch_refresh", True, f"startup refresh: {len(res or {})} branches")
            except Exception as e:  # noqa: BLE001
                self.store.event("integrate_error", f"refreshing in-flight branches failed: {e}")
                routines.report(self, "branch_refresh", False, f"refreshing in-flight branches failed: {e}")

    def _check_conflicts(self, base: str) -> None:
        """Send tickets whose branch no longer merges onto the base back to the programmer."""
        busy = {r["ticket_id"] for r in self.store.active_runs()}
        for t in self.board.tickets():
            branch = t.meta.get("branch")
            if (t.status not in ("review", "testing", "ready_to_merge") or not branch or t.id in busy
                    or not gitops.ref_exists(self.cfg.repo, f"refs/heads/{branch}")):
                continue
            lane = self._hotfix_lane(t)
            if self.cfg.git.auto_merge and self.cfg.limits.conflict_resolver and not lane:
                continue  # merge() handles it (rules, resolver, then the programmer), also for review/testing
            onto = self.cfg.git.release_branch if lane else self.cfg.git.work_branch
            ref = self._base_ref(t) if lane else base
            if gitops.merges_cleanly(self.cfg.repo, branch, ref) is False:
                try:
                    sha = gitops.git("rev-parse", ref, cwd=self.cfg.repo)
                except gitops.GitError:
                    sha = None
                self._conflict(t, f"branch {branch} no longer merges cleanly onto {onto}: "
                                  f"programmer, rebase onto {onto} (in your workspace it is also called "
                                  "origin/main) and resolve the conflicts", sha)
                self.notify(f"{t.id} “{t.title}” conflicts with {onto}; sent back to rebase",
                            t.id, kind="conflict", push=False)
