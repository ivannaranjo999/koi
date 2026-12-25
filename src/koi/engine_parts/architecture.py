"""The weekly architecture review in Engine: file its ticket, give the run the scan, act on its result."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from koi import arch_review, archscan, gitops, routines
from koi.board import Ticket, render

# The run's own base (`_base_ref`: the work branch, local without a remote) as `gitops.prepare_workspace` names it in
# every workspace. The host's name for it does not exist there.
RUN_BASE = "refs/remotes/origin/main"


class ArchitectureMixin:
    def _architecture_review_safe(self) -> None:
        """Every tick: file the review ticket when it is due or asked for. A failure must never break the tick."""
        if not self.cfg.architecture_review.enabled:
            return
        try:
            now = dt.datetime.now(dt.timezone.utc)
            since = self.store.get(arch_review.SINCE_KEY)
            if not since:  # not `routines_since`: an update of an old project must not start a review at once
                self.store.set(arch_review.SINCE_KEY, since := now.isoformat(timespec="seconds"))
            asked = self.store.get(arch_review.ASKED_KEY) == "1"
            last = routines.load_state(self, arch_review.NAME).get("last_run")
            if not asked and not arch_review.due(dt.datetime.fromisoformat(last) if last else None,
                                                 dt.datetime.fromisoformat(since), now):
                return
            self.store.set(arch_review.ASKED_KEY, "")
            self._file_review(self._review_head())
        except Exception as e:  # noqa: BLE001
            self.store.event(arch_review.NAME, f"failed: {type(e).__name__}: {e}")
            routines.report(self, arch_review.NAME, False, f"failed: {type(e).__name__}: {e}")

    def architecture_review(self) -> str:
        """By hand (`koi job run architecture_review`, the dashboard): ignores the week, not the skips."""
        if not self.cfg.architecture_review.enabled:
            return "architecture review did not run (architecture_review.enabled is false)"
        head = self._review_head()
        if not head:  # the dashboard container has no repository: the running koi files it
            self.store.set(arch_review.ASKED_KEY, "1")
            return "architecture review queued: the running koi files it on its next turn"
        return self._file_review(head)

    def _review_head(self) -> str:
        """The commit a review would look at: the tip tickets start from (HEAD while koi, never started, has not made the
        work branch yet). Empty when the repository cannot be read."""
        g = self.cfg.git
        try:
            return self._commit_of(gitops.base_ref(self.cfg.repo, g.remote, gitops.branch_base(g, False))) \
                or self._commit_of("HEAD")
        except (gitops.GitError, OSError):
            return ""

    def _commit_of(self, rev: str) -> str:
        return gitops.git("rev-parse", "--verify", "-q", f"{rev}^{{commit}}", cwd=self.cfg.repo, check=False).strip()

    def _file_review(self, head: str) -> str:
        """File the review ticket at `head`, or record why not. A skip is a normal outcome, never a bad one."""
        sha, hot = self.store.get(arch_review.SHA_KEY), []
        if head:
            hot = archscan.changed(self.cfg.repo, sha, head)
            known = bool(sha and self._commit_of(sha))  # a rewritten history starts over
        why = arch_review.skip_reason(self.board.tickets(), bool(hot) or not known) if head \
            else "the repository has no commit to review"
        if why:
            text = f"nothing filed: {why}"
            self.store.event(arch_review.NAME, text)
        else:
            touches = [h.path for h in hot[:arch_review.MAX_TOUCHES]]
            t = self.board.create(arch_review.TITLE, arch_review.body(), kind="chore", priority=3, requested_by="koi",
                                  status=arch_review.first_stage(self.cfg.workflow).id, review=arch_review.MARK,
                                  **({"touches": touches} if touches else {}))
            text = f"filed {t.id}"
            self.store.event(arch_review.NAME, f"filed the review ticket ({len(hot)} changed code files)", t.id)
        routines.report(self, arch_review.NAME, True, text, kind="ok")
        return f"architecture review: {text}"

    def _write_architecture(self, t: Ticket, role: str, ctx: Path, repo: Path) -> bool:
        """Write the scan to ctx/architecture.md, only for the architect. A failure never stops the run."""
        if role != arch_review.ROLE:
            return False
        try:
            (ctx / "architecture.md").write_text(
                archscan.report(repo, self.store.get(arch_review.SHA_KEY), RUN_BASE, self.cfg.code))
            return True
        except Exception as e:  # noqa: BLE001
            self.store.event("stage_context_error", f"could not write the architecture scan: {e}", t.id)
            return False

    def _after_architect(self, t: Ticket, result: dict, workdir: Path, run_id: int) -> None:
        """The review ended well: file its one cleanup ticket (or nothing) and remember the commit it looked at."""
        found = arch_review.cleanup(sorted((workdir / "out" / "tickets").glob("*.md")))
        if found:
            meta, body, extra = found
            merged = workdir / "out" / "cleanup.md"
            merged.write_text(render(meta, body))
            tid = self._import_tickets(self.board.get(t.id), [merged])[0]
            self._once("cleanup", lambda: self.board.update(
                tid, priority=meta["priority"],  # not the review's, which a person may have changed
                log=f"architect: cleanup of the review {t.id} (run {run_id})") and None)
            if extra:
                self._once("extra", lambda: self.store.event(
                    arch_review.NAME, f"{extra} more ticket file(s) added to {tid} as further findings: "
                    "a review files one ticket", t.id))
            self.board.update(t.id, status="split", attempts=0, log=f"architect: filed the cleanup ticket {tid}")
            why = f"filed one cleanup ticket, {tid}"
        else:
            why = str(result.get("summary") or "").strip() or "nothing worth a cleanup ticket"
            self.board.update(t.id, status="done", attempts=0, log=f"architect: nothing to clean up: {why}")
        self._decide("review", "cleanup" if found else "clean", why, t.id, {"run": run_id})
        self.notify(f"{t.id} “{t.title}”: {why}", t.id, kind="planned", push=False)
        sha = gitops.git("rev-parse", "--verify", "-q", RUN_BASE, cwd=workdir / "repo", check=False).strip()
        if sha:
            self.store.set(arch_review.SHA_KEY, sha)
