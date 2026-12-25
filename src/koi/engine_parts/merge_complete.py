"""The end of a merge: land it, or start over, or send the ticket back (see merge.py)."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import time
from pathlib import Path

from koi import check_reuse, gitops, push_text, ticket_ids
from koi.board import Ticket
from koi.engine_parts.common import BUILD_ROLES


MERGE_TIMEOUTS = 3  # test runs of one merge that may time out before a human looks


class MergeCompleteMixin:
    def _verify_saved_s(self) -> float:
        """Median seconds of the last 5 verifies that ran (earlier merge decisions); 0 when none."""
        import statistics
        durs: list[float] = []
        try:
            for d in self.store.decisions(None, 300):
                data = d.get("data") or {}
                if d.get("kind") != "merge" or data.get("verify") != "ran":
                    continue
                v = (data.get("timings") or {}).get("verify")
                if isinstance(v, (int, float)):
                    durs.append(float(v))
                if len(durs) >= 5:
                    break
        except Exception:  # noqa: BLE001 - a statistic must not stop a merge
            return 0.0
        return round(statistics.median(durs), 1) if durs else 0.0

    def _reusable_check(self, members: list[Ticket], ws: Path, base: str) -> int:
        """The number of the koi check whose result covers this merge onto `base`, else 0. One ticket,
        the verify command is the command that ran (or one the CI check ran green: `covers`), and either the merged
        tree (computed here, by koi) is the tree that passed, or `check_reuse.still_valid` says the check still
        counts for this branch tip and base. Anything else verifies again."""
        g = self.cfg.git
        if len(members) != 1 or not g.verify_command or self._hotfix_lane(members[0]):
            return 0
        try:
            rec = json.loads(self.store.get(f"check_result:{members[0].id}") or "null")
            vc = g.verify_command.strip()
            if not rec:
                return 0
            if rec.get("tree") != gitops.tree_id(ws, "HEAD") and not check_reuse.still_valid(
                    self.cfg.repo, rec, gitops.git("rev-parse", "HEAD^2", cwd=ws), base):  # HEAD^2: the branch tip
                return 0
            if rec.get("cmd") != vc and vc not in (rec.get("covers") or []):
                return 0
            return int(rec.get("n") or 0)
        except (ValueError, TypeError, gitops.GitError):
            return 0

    def _base_moved(self, t: Ticket, members: list[Ticket], ws: Path, old: str, new: str) -> bool:
        """Somebody pushed while the merge was tested green: start over. The result is kept as a check result, so the
        tests run again only when the new commits touch the same files."""
        self.store.event("merge", f"base moved ({old[:8]} -> {new[:8]}): merging again", t.id)
        if len(members) == 1 and self.cfg.git.verify_command:
            self.store.set(f"check_result:{members[0].id}", json.dumps({
                "tree": gitops.tree_id(ws), "sha": gitops.git("rev-parse", "HEAD^2", cwd=ws), "base": old,
                "cmd": self.cfg.git.verify_command.strip(), "n": int(self.store.get("check_seq") or 0) + 1}))
            self.store.set("check_seq", str(int(self.store.get("check_seq") or 0) + 1))
        return self.merge(t)

    def _merge_timed_out(self, t: Ticket) -> None:
        g, key = self.cfg.git, f"merge_timeouts:{t.id}"
        n = int(self.store.get(key) or 0) + 1
        self.store.set(key, str(n) if n < MERGE_TIMEOUTS else None)
        self.store.event("merge", f"tests timed out after {g.verify_timeout_min} min ({n} of {MERGE_TIMEOUTS})", t.id)
        if n < MERGE_TIMEOUTS:
            self.board.update(t.id, log=f"merging: tests timed out after {g.verify_timeout_min} min, trying again")
            self._last_remote_sync = dt.datetime.min.replace(tzinfo=dt.timezone.utc)  # at the next tick
            return
        self._needs_human(t, f"the merge tests timed out {n} times (limit {g.verify_timeout_min} min, "
                             "git.verify_timeout_min): a test may hang, or the tests need more time or CPUs "
                             "(limits.verify_cpus)")

    def _complete_merge(self, t: Ticket, members: list[Ticket], ws: Path, remote: str | None, ctx: dict, code: int,
                        output: str, reused: int = 0) -> bool:
        """The merge in ws was tested (`code`/`output`; `ctx`: info = its commit, base, timings): land it, or say who
        fixes it. When the base moved meanwhile the merge starts over; `_reusable_check` may keep the test result."""
        g, repo = self.cfg.git, self.cfg.repo
        info, grouped = ctx["info"], len(members) > 1
        if code != 0 and self._infra_command(code, output, t.id):
            self.store.event("runner_gate", "merge tests could not start (Docker); the merge waits", t.id)
            return False  # stays ready_to_merge; no bounce, no counters; `merge` waits for the gate
        if code == 124:  # too slow or a hanging test, not failed code: nobody is blamed, the merge starts over
            self._merge_timed_out(t)
            return False
        if code != 0:
            group_note = (f"\nThe merged code held {', '.join(m.id for m in members)} together "
                          "(they ship together); any of them may cause it.\n") if grouped else ""
            solved = [m.id for m in members if self.store.get(f"resolution:{m.id}")]
            for m in members:
                if not solved:
                    self._judge(m.id, "reviewer", 0)  # approved code that fails once merged
                    self._judge(m.id, BUILD_ROLES, 0)
                self.board.add_handoff(m.id, "coordinator", (
                    f"# {m.id} · coordinator\n## Checks failed after merging with the latest "
                    f"{g.work_branch}\nCommand: `{g.verify_command}` (exit {code})\n{group_note}\n"
                    f"```\n{output[-3000:]}\n```\n\n"
                    f"## Next step\nRebase onto {g.work_branch} (in your workspace it is also called `origin/main`) and fix the failures.\n"))
            why = f"`{g.verify_command}` failed on the merged code"
            for mid in solved:
                self.store.set(f"resolution:{mid}", None)
            if solved:  # the solved conflict may have caused it, not the builder: not a bounce
                self._conflict(self.board.get(solved[-1]), f"{why}, after its merge conflict was solved")
            else:
                self._bounce(self.board.get(members[-1].id), why)
            return False
        if (now := self._base_sha()) and now != ctx["base"]:
            return self._base_moved(t, members, ws, ctx["base"], now)
        p0 = time.monotonic()
        self._landing = t.id
        try:
            with self.showing("merge", [m.id for m in members]):
                gitops.publish_merge(repo, ws, info, remote, g.work_branch)
        except gitops.GitError:
            if remote:
                gitops.fetch_remote(repo, remote)
            now = self._base_sha()
            if not now or now == ctx["base"]:
                raise
            return self._base_moved(t, members, ws, ctx["base"], now)
        finally:
            self._landing = None
        timings = {**ctx["timings"], "push": time.monotonic() - p0}
        timings = {k: round(v, 1) for k, v in timings.items()}
        extra_data: dict = {"timings": timings}
        if g.verify_command:
            extra_data["verify"] = "reused" if reused else "ran"
            if reused:
                extra_data["saved_s"] = self._verify_saved_s()
        ids = [m.id for m in members]
        for m in members:
            solved_by = self.store.get(f"resolution:{m.id}")
            for key in ("resolver", "resolution", "merge_timeouts"):
                self.store.set(f"{key}:{m.id}", None)
            together = f", together with {', '.join(i for i in ids if i != m.id)}" if grouped else ""
            extra = {"conflict_with_base": False} if self.board.get(m.id).meta.get("conflict_with_base") else {}
            self._judge_merged(m.id)
            if not solved_by and not int(self.board.get(m.id).meta.get("conflicts") or 0):
                self.store.event("merge", "kind=none", m.id)  # clean merge (conflicts counted when they happen)
            waits = sorted((i for i in self._parked_merge if i not in ids), key=ticket_ids.sort_key)
            while_ = f"; merged while {', '.join(waits)} waits" if waits else ""
            self._unpark_merge(m.id)
            self.board.update(m.id, status="done", merged=info[:12], **extra,
                              log=f"merged into {g.work_branch} ({info[:12]}{together}{while_})")
            if reused:
                self.store.event("check", f"verify reused from koi check {reused}", m.id)
            self.store.set(f"check_result:{m.id}", None)
            self._decide("merge", "merged", (f"verify reused from koi check {reused}, " if reused else "checks passed, ")
                         + f"merged into {g.work_branch}{together}", m.id,
                         {"sha": info[:12], "conflict": solved_by or "none",
                          **({"verify_reused": reused} if reused else {}), **extra_data})
            if (why := self._blocking_why(m.id)):
                self._needs_human(self.board.get(m.id), why, return_to="done")
        short = push_text.merged(ids, sum(self.store.cost_for_ticket(i) for i in ids))
        if grouped:
            self.notify(f"{', '.join(ids)} merged together into {g.work_branch} ✔", t.id, kind="done", short=short)
        else:
            self.notify(f"{t.id} “{t.title}” merged into {g.work_branch} ✔", t.id, kind="done", short=short)
        for m in members:
            self._note_unreleased(m.id)
            self.apply_brain(self.board.get(m.id))
            if g.delete_merged_branch:
                gitops.delete_branch(repo, m.meta["branch"], remote)
        if (remote and gitops.fast_forward_checkout(repo, remote, g.work_branch)
                and g.self_update and g.work_branch == g.release_branch):
            self.self_updated = True
        try:
            self.integrate_early(ids, wait=False)
        except Exception as e:  # never undo or fail the merge that triggered it
            self.store.event("integrate_error", f"updating in-flight branches failed: {e}", t.id)
        return True
