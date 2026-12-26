"""Merging, from `ready_to_merge` to the work branch. One merge at a time.

    ready -> prepare -> tests -> landed
               | conflict: rules, then the resolver agent -> saved in the ticket's branch -> ready again

There is no other state to keep: `_merges` holds the one merge whose rules or tests run in the background,
`_parked_merge` the tickets whose conflict waits for a free resolver. Whatever goes wrong (restart, timeout, the base
moved), the merge simply starts over from the ticket's branch, which already holds every solved conflict."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from koi import conflicts, gitops, jobs, sweep, ticket_ids
from koi.board import Ticket


class MergeMixin:
    def merge(self, t: Ticket) -> bool:
        """Try to land a ready ticket. False when it has not landed yet (tests or a resolver run, or it waits); calling
        it again is always safe: it starts over from the ticket's branch.

        A ticket with `ships_with` partners merges only together with all of them, verified once and pushed once."""
        g, repo = self.cfg.git, self.cfg.repo
        if t.id in self._merges or self._runner_gate_closed():
            return False  # its tests or rules run in the background, or Docker is broken
        if not self._merge_slot_free():
            self._lane_held.add(t.id)  # it still lands before an overlapping check (merge_lane.py)
            return False
        branch = t.meta.get("branch")
        if not branch or not gitops.ref_exists(repo, f"refs/heads/{branch}"):
            self._needs_human(t, "ready to merge but its branch is missing")
            return False
        todo, waiting = self.ship_state(t)
        if waiting:
            return False  # stays ready_to_merge until every partner is
        members = todo if len(todo) > 1 else [t]
        if self._hotfix_lane(t):
            members = [t]  # a hotfix never ships together with anything else
        busy = {r["ticket_id"] for r in self.store.active_runs()}
        if any(m.id in busy for m in members):
            return False  # e.g. its conflict resolver is still running
        if self._merge_blocked_by(members):
            self._lane_held.add(t.id)  # landing now would spoil a running check (merge_lane.py)
            return False
        self._lane_held.discard(t.id)
        remote = g.remote if gitops.has_remote(repo, g.remote) else None
        ws = self.cfg.runs_dir / f"merge-{t.id}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            if remote:
                gitops.fetch_remote(repo, remote)
            gitops.ensure_work_branch(repo, remote, g.work_branch, g.release_branch)
            if self._hotfix_lane(t):
                return self._merge_hotfix(t, ws, remote)
            gitops.prepare_workspace(repo, ws, gitops.base_ref(repo, g.remote, g.work_branch), None)
            return self._merge_members(t, members, ws, remote)
        except gitops.GitError as e:
            self._unpark_merge(t.id)  # the next `sync_remote` tries again, not every tick
            self.notify(f"{t.id}: auto-merge failed, will retry: {e}", t.id, kind="error")
            return False
        finally:
            if t.id not in self._merges:  # tests or rules running in the background still need the workspace
                shutil.rmtree(ws, ignore_errors=True)

    def _merge_slot_free(self) -> bool:
        """One merge at a time: what is tested is then exactly what lands. None while a release is tested, or when koi is
        about to restart."""
        return not (self._merges or self._release_job or self.restart_pending or self.self_updated)

    def _merge_members(self, t: Ticket, members: list[Ticket], ws: Path, remote: str | None) -> bool:
        """Merge the members into the checked-out base in ws, then test and land them. A conflict is solved first
        (`_solve_conflict`), saved in the ticket's branch, and the merge starts over."""
        repo, t0 = self.cfg.repo, time.monotonic()
        base = info = gitops.git("rev-parse", "HEAD", cwd=ws)
        for i, m in enumerate(members):
            mb = m.meta["branch"]
            gitops.git("fetch", "-q", str(repo), f"+refs/heads/{mb}:refs/heads/{mb}", cwd=ws)
            author, tr = self._identity([m])
            gitops.set_trailers(ws, tr)  # the hook also covers a merge concluded later
            gitops.set_author(ws, author)
            ok, res = gitops.merge_keep_conflict(ws, mb, f"{m.id}: {m.title} (merged by koi)")
            if ok:
                info = str(res)
            elif self.cfg.limits.conflict_resolver:
                return self._solve_conflict(t, members, i, ws, remote, list(res))
            elif gitops._resolve_union(ws, list(res)):  # resolver off: union files only
                info = gitops.conclude_merge(ws)
            else:
                gitops.abort_merge(ws)
                self._conflict_to_programmer(m, members, i, list(res))
                return False
        ctx = {"info": info, "base": base, "timings": {"fetch_merge": time.monotonic() - t0}}
        reused = self._reusable_check(members, ws, base)
        if reused or not self.cfg.git.verify_command:
            return self._complete_merge(t, members, ws, remote, ctx, 0, "", reused=reused)
        self._submit_verify("merge", t, ws, remote, members=members, **ctx)
        return False  # `poll_background` lands it when the tests end

    # ------------------------------------------------------------ conflicts
    def _solve_conflict(self, t: Ticket, members: list[Ticket], at: int, ws: Path, remote: str | None,
                        files: list[str]) -> bool:
        """Run the automatic rules (`conflicts.apply_rules`) on the background pool; `_after_rules` goes on."""
        g, runner, name = self.cfg.git, self.runner, f"merge-{t.id}"
        msg = f"{members[at].id}: resolve conflicts with {g.work_branch}\n"  # it lands in the branch, not in the base
        Path(gitops.git("rev-parse", "--absolute-git-dir", cwd=ws), "MERGE_MSG").write_text(msg)
        self._merges[t.id] = {"kind": "rules", "ticket": t.id, "ws": ws, "remote": remote, "at": at,
                              "members": [m.id for m in members], "files": files}
        rules, timeout = g.conflict_rules, g.verify_timeout_min * 60
        if not self.background.submit(
                f"rules:{t.id}", lambda: conflicts.apply_rules(
                    ws, files, rules, lambda w, c, to: runner.run_command(w, c, to, name=name), timeout),
                label="conflict rules", ticket_id=t.id):
            self._merges.pop(t.id, None)
            return False
        for m in members:
            self.board.update(m.id, log="merging: resolving conflicts")
        return False

    def _after_rules(self, t: Ticket, members: list[Ticket], at: int, ws: Path, files: list[str], rules) -> bool:
        """The rules ran in the mid-merge ws: save and go on, or start the resolver, or ask the programmer."""
        m = members[at]
        if not rules.remaining:
            base_ids = conflicts.base_ticket_ids(ws, files)  # needs MERGE_HEAD: before the merge is concluded
            gitops.conclude_merge(ws)
            self._save_resolution(m, ws, "auto", files, base_ids, ", ".join(sorted({r for _, r in rules.applied})))
            return self.merge(t)
        left = ", ".join(rules.remaining)
        if self._resolver_budget_spent(m.id):
            n = self.cfg.limits.max_resolver_runs
            self._unpark_merge(t.id)
            self.store.event("conflict", f"merge conflict in {left}: resolver budget ({n}) spent, a human resolves it", m.id)
            self._needs_human(m, f"conflicts in {left}; resolver budget {n} of {n} spent")
            return False
        state = self._start_resolver(t, members, at, ws, rules.remaining)
        if state == "later":
            self.store.event("conflict", f"merge conflict in {left}: resolver cannot start now, will retry", m.id)
        elif state == "exhausted":
            self._conflict_to_programmer(m, members, at, files)
        return False

    def _save_resolution(self, m: Ticket, ws: Path, how: str, files: list[str], base_ids: list[str],
                         detail: str) -> None:
        """A conflict is solved in ws (one merge commit): put it in the ticket's branch at once. From then on the
        branch merges cleanly, so a restart, failed tests or another merge can never lose the resolution."""
        g = self.cfg.git
        remote = g.remote if g.push and gitops.has_remote(self.cfg.repo, g.remote) else None
        gitops.save_resolution(self.cfg.repo, ws, m.meta["branch"], remote)
        self.store.set(f"resolution:{m.id}", how)
        self._record_pair(m.id, base_ids, files)
        self._conflict_event(m.id, how, files, detail)
        self.board.update(m.id, conflict_with_base=False, log=f"merge conflict solved ({how}) and saved in the branch")
    # ---------------------------------------------------------------- tests
    def _merges_in_flight(self) -> list[str]:
        """Ids of every merge in flight in any form: preparing/verifying (`_merges`), pushing, parked for the
        conflict resolver, or a resolver run active (also after a restart, from the store)."""
        ids = set(self._merges) | set(self._parked_merge)
        if self._landing:
            ids.add(str(self._landing))
        ids |= {str(r["ticket_id"]) for r in self.store.active_runs() if r["role"] == "resolver" and r["ticket_id"]}
        try:
            ids |= {t.id for t in self.board.tickets() if t.status == "ready_to_merge"
                    and self.store.get(f"merge_parked:{t.id}")}
        except Exception:
            pass
        return sorted(ids, key=ticket_ids.sort_key)

    def _base_sha(self) -> str | None:
        g = self.cfg.git
        try:
            return gitops.git("rev-parse", gitops.base_ref(self.cfg.repo, g.remote, g.work_branch), cwd=self.cfg.repo)
        except gitops.GitError:
            return None

    def _verify_plan(self, ws: Path, related: bool = True) -> tuple[str, str]:
        """(command, cpus) of a merge verify: pytest gets xdist when installed and, with `git.verify_related_first`,
        its related tests first (`related && full`, one background job). Other commands run as configured."""
        from koi import detect
        g = self.cfg.git
        cpus = detect.verify_cpu_count(self.cfg.limits.verify_cpus)
        cmd = g.verify_command or ""
        if not detect.is_pytest(cmd):
            return cmd, cpus
        rel: list[str] = []
        if related and g.verify_related_first:
            try:
                changed = gitops.git("diff", "--name-only", "HEAD^1", "HEAD", cwd=ws).splitlines()
                tests = [f for f in gitops.git("ls-files", "*test_*.py", cwd=ws).splitlines()]
                rel = detect.related_tests(changed, tests)
            except gitops.GitError:
                rel = []
        return detect.related_first(cmd, rel, detect.parallel_verify(cmd, cpus), cpus), cpus

    def _submit_verify(self, kind: str, t: Ticket, ws: Path, remote: str | None, members: list[Ticket] | None = None,
                       rerun: str = "", **ctx) -> None:
        """Run `verify_command` (or `rerun`) in ws on the background pool; `poll_background` goes on with the result."""
        name, timeout, runner = f"merge-{t.id}", self.cfg.git.verify_timeout_min * 60, self.runner
        members = members or [t]
        cmd, cpus = self._verify_plan(ws, related=kind == "merge")
        ctx.setdefault("related_first", cmd != self._verify_plan(ws, related=False)[0])
        self._merges[t.id] = {"kind": kind, "ticket": t.id, "ws": ws, "remote": remote, "rerun": rerun,
                              "members": [m.id for m in members], "verify_t0": time.monotonic(), **ctx}
        self._unpark_merge(t.id)
        self.background.submit(f"merge:{t.id}", lambda: runner.run_command(ws, rerun or cmd, timeout, name=name, cpus=cpus),
                               label=f"{kind} tests", ticket_id=t.id)
        for m in members:
            self.board.update(m.id, log="merging: running tests")

    def _rerun_failed(self, t: Ticket, members: list[Ticket], ctx: dict, output: str) -> bool:
        """Tests failed on the merged code: before anybody is blamed, run only the failed tests once more, alone.
        A test that fails only now and then must not send the ticket back."""
        if ctx["rerun"]:
            return False
        plan = sweep.confirm_command(self.cfg.git.verify_command or "", output, bool(ctx["related_first"]),
                                     full=self._verify_plan(ctx["ws"], related=False)[0])
        if plan is None:
            return False
        cmd, ids = plan
        keep = {k: ctx[k] for k in ("info", "base", "timings", "related_first")}
        self._submit_verify("merge", t, ctx["ws"], ctx["remote"], members=members, rerun=cmd, rerun_ids=ids, **keep)
        self.store.event("merge", f"tests failed on the merge, running them once more: {', '.join(ids)}", t.id)
        return True

    def _note_flaky(self, t: Ticket, ids: list[str]) -> None:
        text = f"passed when run again, so the merge goes on (unreliable test): {', '.join(ids)}"
        self.store.event("merge", text, t.id)
        self.board.update(t.id, log=f"merging: {text}")

    def poll_background(self) -> None:
        """Finish the merge or hotfix whose verify command ended (engine thread; called every tick)."""
        for fin in self.background.poll():
            if (why := self._stopped_jobs.pop(fin.key, None)):
                self._finish_stopped_job(fin, why)
                continue
            if fin.key == "release":
                self._release_tested(fin)
                continue
            if fin.key.startswith("refresh:"):
                self._finish_refresh(fin)
                continue
            if fin.key.startswith("check:"):
                try:
                    self._finish_check(fin)
                except Exception as e:  # noqa: BLE001
                    self.store.event("check_error", f"finishing the check failed: {e}", fin.ticket_id)
                continue
            if fin.key.startswith("mcp:"):
                self._finish_mcp_probe(fin)
                continue
            if fin.key.startswith("sweep:"):
                self._finish_sweep(fin)
                continue
            ctx = self._merges.get(fin.ticket_id or "")
            if (not fin.key.startswith(("merge:", "rules:")) or not ctx
                    or fin.key.split(":", 1)[0] != ("rules" if ctx["kind"] == "rules" else "merge")):
                continue
            del self._merges[ctx["ticket"]]
            self._retry_held()  # a merge slot is free again
            ws = ctx["ws"]
            try:
                if fin.error is not None:
                    raise fin.error
                t = self.board.get(ctx["ticket"])
                members = [self.board.get(mid) for mid in ctx["members"]]
                if any(m.status != "ready_to_merge" for m in members):
                    self.store.event("merge_error", "tickets changed while the merge tests ran; starts over later",
                                     t.id)
                elif ctx["kind"] == "rules":
                    self._after_rules(t, members, ctx["at"], ws, ctx["files"], fin.result)
                elif ctx["kind"] == "hotfix":
                    code, output = fin.result
                    self._complete_hotfix(t, ws, ctx["remote"], ctx["rel"], ctx["tag"], ctx["version"], code, output)
                else:
                    code, output = fin.result
                    if code == 1 and self._rerun_failed(t, members, ctx, output):
                        continue  # the merge waits for the failed tests alone
                    if code == 0 and ctx["rerun"]:
                        self._note_flaky(t, ctx["rerun_ids"])
                    ctx["timings"]["verify"] = time.monotonic() - ctx["verify_t0"]
                    self._complete_merge(t, members, ws, ctx["remote"], ctx, code, output)
            except gitops.GitError as e:
                self.notify(f"{ctx['ticket']}: auto-merge failed, will retry: {e}", ctx["ticket"], kind="error")
            except Exception as e:  # noqa: BLE001 - one bad merge must not stop the loop
                self.store.event("merge_error", f"finishing the merge failed: {e}", ctx["ticket"])
            finally:
                if ctx["ticket"] not in self._merges:  # a retry (merge again) may have started a new one
                    shutil.rmtree(ws, ignore_errors=True)

    def background_state(self) -> list[dict]:
        """What runs in the background, for state.json (so koi is not reported as idle or stopped)."""
        checks = [{"kind": "check", "ticket": tid, "state": "running the full check"} for tid in sorted(self._checks, key=ticket_ids.sort_key)]
        merges = [{"kind": c["kind"], "ticket": c["ticket"],
                   "state": "resolving conflicts" if c["kind"] == "rules" else "running tests"}
                  for c in self._merges.values()]
        landing = [{"kind": "landing", "ticket": self._landing, "state": "pushing to the base branch"}] \
            if self._landing else []
        release = [{"kind": "release", "ticket": None, "state": f"testing {self._release_job['tag']}"}] if self._release_job else []
        return merges + landing + checks + release

    def merges_under_test(self) -> bool:
        return bool(self._merges or self._landing or self._release_job)

    def clear_stale_workspaces(self) -> None:
        """Remove what a merge or refresh cut short by a restart left; it is redone. Only the koi process that runs
        the project may call this: commands and the dashboard build an Engine too, while a merge is being tested."""
        if self.cfg.runs_dir.is_dir():
            for stale in [*self.cfg.runs_dir.glob("merge-*"), *self.cfg.runs_dir.glob("integrate-*")]:
                shutil.rmtree(stale, ignore_errors=True)

    def stop_background(self) -> None:
        """koi stops or restarts itself: end the background commands (merge tests, full checks, sweeps), whose result
        nobody would read. Agent runs are not touched; tickets keep their status, so the next start runs them again."""
        job_of = {"merge": "merge", "rules": "merge", "check": "check"}  # background key -> `run_command` job name
        stop = getattr(self.runner, "stop_command", lambda name: None)

        def stop_job(key: str) -> None:
            kind, _, tid = key.partition(":")
            if key == "release":
                stop("release")
            if kind in job_of:
                stop(f"{job_of[kind]}-{tid}")

        self.background.cancel_all(stop_job)
        getattr(self.runner, "stop_commands", lambda: None)()  # the unnamed ones too (sweeps)
        for tid in list(self._refreshing):
            shutil.rmtree(self.cfg.runs_dir / f"integrate-{tid}", ignore_errors=True)
        self._refreshing.clear()
        self._sweep_jobs.clear()
        for c in self._merges.values():  # tickets stay ready_to_merge: the next start merges them again
            shutil.rmtree(c["ws"], ignore_errors=True)
        self._merges.clear()
        self._drop_release()
        jobs.forget_workers(self)
        self.show_running()  # nothing of it runs any more: koi status must not say so while koi is stopped
