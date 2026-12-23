"""Merge completion of Engine: merge from, remerge, reuse check, complete merge."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import time
from pathlib import Path

from koi import check_reuse, conflicts, gitops, paths
from koi.board import Ticket
from koi.engine_parts.common import BUILD_ROLES


MERGE_TIMEOUTS = 3  # test runs of one merge that may time out before a human looks


class MergeCompleteMixin:
    def _merge_from(self, t: Ticket, members: list[Ticket], ws: Path, start: int, remote: str | None,
                    resolved: dict[str, dict]) -> bool:
        """Merge members[start:] into the checked-out ws, then verify, publish and record the merge.

        On a conflict: automatic rules (`conflicts.apply_rules`), then a resolver run that continues here when
        it ends (`_finish_resolver`), then the programmer handoff (`_conflict`, not a bounce). `resolved` maps
        member id -> how its conflict was resolved ({"how": "auto"|"resolver", "extra": [...], "diff": ...})."""
        g, repo = self.cfg.git, self.cfg.repo
        t0 = time.monotonic()  # per call, so a resumed merge after a resolver doesn't count the resolver's time
        grouped = len(members) > 1
        info = gitops.git("rev-parse", "HEAD", cwd=ws)
        for i in range(start, len(members)):
            m = members[i]
            mb = m.meta["branch"]
            gitops.git("fetch", "-q", str(repo), f"+refs/heads/{mb}:refs/heads/{mb}", cwd=ws)
            author, tr = self._identity([m])
            gitops.set_trailers(ws, tr)  # the hook also covers conclude_merge for this member
            gitops.set_author(ws, author)
            ok, res, replayed = gitops.merge_with_memory(ws, mb, f"{m.id}: {m.title} (merged by koi)")
            if ok:
                info = str(res)
                if replayed:
                    resolved[m.id] = {"how": "replayed", "files": replayed}
                    self.store.event("merge", "resolution replayed from memory (no AI)", m.id)
                continue
            files = list(res)
            if self.cfg.limits.conflict_resolver:
                if self._submit_rules(t, members, i, ws, remote, files, resolved):
                    return False  # the rule commands run in the background; `_after_rules` goes on
                rules = conflicts.apply_rules(ws, files, g.conflict_rules, self.runner.run_command,
                                              g.verify_timeout_min * 60)
                return self._after_rules(t, members, i, ws, remote, resolved, files, rules)
            elif gitops._resolve_union(ws, files):  # resolver off: union files only, as before
                info = gitops.conclude_merge(ws)
                continue
            gitops.abort_merge(ws)
            self._conflict_to_programmer(m, members, i, files)
            return False
        timings: dict[str, float] = {}
        timings["fetch_merge"] = time.monotonic() - t0
        reused = self._reusable_check(members, ws, resolved)
        if reused:
            return self._complete_merge(t, members, ws, info, remote, resolved, 0, "", reused=reused, timings=timings)
        if g.verify_command:
            if self._submit_verify("merge", t, ws, remote, members=members, info=info, resolved=resolved,
                                   timings=timings):
                return False  # tests run in the background; `_complete_merge` finishes the merge
            v0 = time.monotonic()
            with self._busy(f"running merge tests for {', '.join(x.id for x in members)}"):
                cmd, cpus = self._verify_plan(ws)
                code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
            timings["verify"] = time.monotonic() - v0
        else:
            code, output = 0, ""
        return self._complete_merge(t, members, ws, info, remote, resolved, code, output, timings=timings)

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

    def _remerge(self, t: Ticket, members: list[Ticket], ws: Path, info: str, remote: str | None,
                 resolved: dict[str, dict], old_base: str, tries: int = 0) -> bool:
        """The tip moved after this merge was prepared and tested on `old_base`: merge the members again on the
        new tip, without AI. If what they change does not overlap the files that landed meanwhile (or the merged
        tree is the tested one) the green test result is reused; otherwise the tests run again. A conflict (or a
        merge that was resolved, or too many moves) starts over with `merge`, which may call the resolver."""
        repo, g = self.cfg.repo, self.cfg.git
        if remote:
            gitops.fetch_remote(repo, remote)
        new_base = self._base_sha()
        if resolved and tries < 3 and new_base and old_base:
            return self._keep_resolved(t, members, ws, info, remote, resolved, old_base, new_base, tries)
        if resolved or tries >= 3 or not new_base or not old_base:
            self.store.event("merge", f"base moved ({old_base[:8]}): preparing the merge again", t.id)
            shutil.rmtree(ws, ignore_errors=True)
            return self.merge(t)
        mine = gitops.changed_files(ws, old_base, info)
        landed = gitops.changed_files(repo, old_base, new_base)
        tested = gitops.tree_id(ws, info)
        shutil.rmtree(ws, ignore_errors=True)
        gitops.prepare_workspace(repo, ws, gitops.base_ref(repo, g.remote, g.work_branch), None)
        gitops.enable_rerere(ws, paths.rerere_dir(self.cfg.name))
        self._set_merge_ctx(t.id, base=new_base)
        info2 = gitops.git("rev-parse", "HEAD", cwd=ws)
        replay: dict[str, dict] = {}
        for m in members:
            mb = m.meta["branch"]
            gitops.git("fetch", "-q", str(repo), f"+refs/heads/{mb}:refs/heads/{mb}", cwd=ws)
            author, tr = self._identity([m])
            gitops.set_trailers(ws, tr)
            gitops.set_author(ws, author)
            ok, res, replayed = gitops.merge_with_memory(ws, mb, f"{m.id}: {m.title} (merged by koi)")
            if ok and replayed:
                replay[m.id] = {"how": "replayed", "files": replayed}
                self.store.event("merge", "resolution replayed from memory (no AI)", m.id)
            if not ok:  # a real new conflict: the normal path (rules, resolver)
                gitops.abort_merge(ws)
                self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): new conflict", t.id)
                shutil.rmtree(ws, ignore_errors=True)
                return self.merge(t)
            info2 = str(res)
        if not replay and (not check_reuse.overlap(repo, mine, landed) or gitops.tree_id(ws, "HEAD") == tested):
            self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): no overlap, "
                                      "test result reused", t.id)
            return self._complete_merge(t, members, ws, info2, remote, {}, 0, "", tries=tries + 1)
        self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): files overlap, "
                                  "running the tests again", t.id)
        if self._submit_verify("merge", t, ws, remote, members=members, info=info2, resolved=replay,
                               tries=tries + 1):
            return False
        with self._busy(f"running merge tests for {', '.join(x.id for x in members)}"):
            cmd, cpus = self._verify_plan(ws)
            code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
        return self._complete_merge(t, members, ws, info2, remote, replay, code, output, tries=tries + 1)

    def _keep_resolved(self, t: Ticket, members: list[Ticket], ws: Path, info: str, remote: str | None,
                       resolved: dict[str, dict], old_base: str, new_base: str, tries: int) -> bool:
        """The base moved after a conflict was resolved and tested: merge the new base INTO the resolved merge
        (no resolver). A conflict starts over with `merge`. No overlap with the files that landed -> the test
        result is reused, else the tests run again."""
        repo, g = self.cfg.repo, self.cfg.git
        try:
            mine = gitops.changed_files(ws, old_base, info)
            landed = gitops.changed_files(repo, old_base, new_base)
            gitops.git("fetch", "-q", str(repo), f"+{gitops.base_ref(repo, g.remote, g.work_branch)}"
                       ":refs/remotes/origin/main", cwd=ws)
            author, tr = self._identity(members)
            gitops.set_trailers(ws, tr)
            gitops.set_author(ws, author)
            ok, res = gitops.merge_keep_conflict(ws, new_base,
                                                 f"{t.id}: update merge onto {g.work_branch} (merged by koi)")
        except gitops.GitError:
            ok, res = False, []
        if not ok:
            gitops.abort_merge(ws)
            self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): "
                                      "base moved: new conflict on the resolved merge", t.id)
            shutil.rmtree(ws, ignore_errors=True)
            return self.merge(t)
        info2 = str(res)
        self._set_merge_ctx(t.id, base=new_base, kept=True)
        if not check_reuse.overlap(repo, mine, landed):
            self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): resolved merge kept, "
                                      "no overlap, test result reused (no AI)", t.id)
            return self._complete_merge(t, members, ws, info2, remote, resolved, 0, "", tries=tries + 1)
        self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): resolved merge kept, "
                                  "files overlap, running the tests again (no AI)", t.id)
        if self._submit_verify("merge", t, ws, remote, members=members, info=info2, resolved=resolved,
                               tries=tries + 1):
            return False
        with self._busy(f"running merge tests for {', '.join(x.id for x in members)}"):
            cmd, cpus = self._verify_plan(ws)
            code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
        return self._complete_merge(t, members, ws, info2, remote, resolved, code, output, tries=tries + 1)

    def _reusable_check(self, members: list[Ticket], ws: Path, resolved: dict[str, dict]) -> int:
        """The number of the koi check whose result covers this merge, else 0. One ticket, no conflict,
        the verify command is the command that ran (or one the CI check ran green: `covers`), and either the merged
        tree (computed here, by koi) is the tree that passed, or `check_reuse.still_valid` says the check still
        counts for this branch tip and base. Anything else verifies again."""
        g = self.cfg.git
        if len(members) != 1 or resolved or not g.verify_command or self._hotfix_lane(members[0]):
            return 0
        try:
            rec = json.loads(self.store.get(f"check_result:{members[0].id}") or "null")
            vc = g.verify_command.strip()
            if not rec:
                return 0
            if rec.get("tree") != gitops.tree_id(ws, "HEAD") and not check_reuse.still_valid(
                    self.cfg.repo, rec, gitops.git("rev-parse", "HEAD^2", cwd=ws),  # the branch tip merged here
                    self._merge_ctx(members[0].id).get("base")):
                return 0
            if rec.get("cmd") != vc and vc not in (rec.get("covers") or []):
                return 0
            return int(rec.get("n") or 0)
        except (ValueError, TypeError, gitops.GitError):
            return 0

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

    def _complete_merge(self, t: Ticket, members: list[Ticket], ws: Path, info: str, remote: str | None,
                        resolved: dict[str, dict], code: int, output: str, reused: int = 0, tries: int = 0,
                        timings: dict[str, float] | None = None) -> bool:
        """The merge in ws is verified (`code`/`output` of the verify command): record a failure, or publish.
        A rejected push (the tip moved) goes through `_remerge`, like a base that moved during the tests."""
        g, repo = self.cfg.git, self.cfg.repo
        grouped = len(members) > 1
        if code != 0 and self._infra_command(code, output, t.id):
            self.store.event("runner_gate", "merge tests could not start (Docker); the merge waits", t.id)
            return False  # stays ready_to_merge; no bounce, no counters; `merge` waits for the gate
        if code == 124:  # too slow or a hanging test, not failed code: nobody is blamed, the merge starts over
            self._merge_timed_out(t)
            return False
        if code != 0:
            if any(r.get("how") == "replayed" for r in resolved.values()):
                shutil.rmtree(paths.rerere_dir(self.cfg.name), ignore_errors=True)
                self.store.event("merge", "replayed resolution failed the tests; memory cleared", t.id)
                self.merge(self.board.get(t.id))  # the normal path: rules, then the resolver
                return False
            by_agent = [mid for mid, r in resolved.items() if r.get("how") == "resolver"]
            if by_agent:  # the resolution may be what broke it: never pushed, next tier or the programmer
                for mid in by_agent:
                    self._resolver_failed(self.board.get(mid),
                                          f"`{g.verify_command}` failed on the resolved merge (exit {code})",
                                          retry=False, output=output)
                self.merge(self.board.get(t.id))
                return False
            group_note = (f"\nThe merged code held {', '.join(m.id for m in members)} together "
                          "(they ship together); any of them may cause it.\n") if grouped else ""
            for m in members:
                self._judge(m.id, "reviewer", 0)  # approved code that fails once merged
                self._judge(m.id, BUILD_ROLES, 0)
                self.board.add_handoff(m.id, "coordinator", (
                    f"# {m.id} · coordinator\n## Checks failed after merging with the latest "
                    f"{g.work_branch}\nCommand: `{g.verify_command}` (exit {code})\n{group_note}\n"
                    f"```\n{output[-3000:]}\n```\n\n"
                    f"## Next step\nRebase onto {g.work_branch} (in your workspace it is also called `origin/main`) and fix the failures.\n"))
            self._bounce(self.board.get(members[-1].id), f"`{g.verify_command}` failed on the merged code")
            return False
        try:  # only tested resolutions are remembered
            gitops.save_rerere(ws, paths.rerere_dir(self.cfg.name))
        except OSError:
            pass
        p0 = time.monotonic()
        self._landing = t.id
        try:
            gitops.publish_merge(repo, ws, info, remote, g.work_branch)
        except gitops.GitError:
            old = self._merge_ctx(t.id).get("base")
            if remote:
                gitops.fetch_remote(repo, remote)
            now = self._base_sha()
            recovered = False
            if not old and now:  # the context was lost (koi restarted): the merge itself says what it was built on
                try:
                    gitops.git("fetch", "-q", str(repo), f"+{gitops.base_ref(repo, g.remote, g.work_branch)}"
                               ":refs/remotes/origin/main", cwd=ws)
                    old = gitops.merge_base(ws, info, now)
                    recovered = True
                except gitops.GitError:
                    old = None
            if not (old and now and now != old):
                raise
            self.store.event("merge", f"push rejected, base moved ({old[:8]} -> {now[:8]})"
                             + ("; base recovered from the merge" if recovered else ""), t.id)
            return self._remerge(t, members, ws, info, remote, resolved, old, tries)
        finally:
            self._landing = None
        timings = {**(timings or {}), "push": time.monotonic() - p0}
        timings = {k: round(v, 1) for k, v in timings.items()}
        extra_data: dict = {"timings": timings}
        if g.verify_command:
            extra_data["verify"] = "reused" if reused else "ran"
            if reused:
                extra_data["saved_s"] = self._verify_saved_s()
        ids = [m.id for m in members]
        for m in members:
            self.store.set(f"resolver:{m.id}", None)
            self.store.set(f"merge_timeouts:{m.id}", None)
            together = f", together with {', '.join(i for i in ids if i != m.id)}" if grouped else ""
            extra = {"conflict_with_base": False} if self.board.get(m.id).meta.get("conflict_with_base") else {}
            self._judge_merged(m.id)
            if m.id not in resolved and not int(self.board.get(m.id).meta.get("conflicts") or 0):
                self.store.event("merge", "kind=none", m.id)  # clean merge (conflicts counted when they happen)
            waits = sorted(i for i in self._parked_merge if i not in ids)
            while_ = f"; merged while {', '.join(waits)} waits" if waits else ""
            self._unpark_merge(m.id)
            self.board.update(m.id, status="done", merged=info[:12], **extra,
                              log=f"merged into {g.work_branch} ({info[:12]}{together}{while_})")
            if reused:
                self.store.event("check", f"verify reused from koi check {reused}", m.id)
            self.store.set(f"check_result:{m.id}", None)
            kept = bool(self._merge_ctx(t.id).get("kept"))
            self._decide("merge", "merged", (f"verify reused from koi check {reused}, " if reused else "checks passed, ")
                         + f"merged into {g.work_branch}{together}"
                         + (", resolved merge kept after the base moved (no AI)" if kept else "")
                         + (", resolution replayed from memory (no AI)"
                            if resolved.get(m.id, {}).get("how") == "replayed" else ""), m.id,
                         {"sha": info[:12], "conflict": resolved.get(m.id, {}).get("how", "none"),
                          **({"kept_resolution": True} if kept else {}),
                          **({"replayed": True} if resolved.get(m.id, {}).get("how") == "replayed" else {}),
                          **({"verify_reused": reused} if reused else {}), **extra_data})
            if (why := self._blocking_why(m.id)):
                self._needs_human(self.board.get(m.id), why, return_to="done")
        for m in members:
            self._clear_merge_ctx(m.id)
        self._clear_merge_ctx(t.id)
        if grouped:
            self.notify(f"{', '.join(ids)} merged together into {g.work_branch} ✔", t.id, kind="done")
        else:
            self.notify(f"{t.id} “{t.title}” merged into {g.work_branch} ✔", t.id, kind="done")
        for mid, r in resolved.items():
            if r.get("extra"):
                self._note_resolution_extra(mid, r, info)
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
