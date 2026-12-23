"""Merge queue of Engine: merge, merge context, rules, verify, background polling."""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from koi import conflicts, gitops, paths, sweep
from koi.board import Ticket


class MergeMixin:
    def merge(self, t: Ticket) -> bool:
        """Merge a ticket branch into the base: fresh base, merge commit, verify, push. Never forces.

        A ticket with `ships_with` partners merges only together with all of them (each one ready_to_merge),
        in order in one scratch workspace, verified once and pushed once; until then this returns False.
        A conflict escalates cheaply (see `_merge_from`): automatic rules, then a resolver agent (the merge
        then finishes when its run ends), then the programmer."""
        g, repo = self.cfg.git, self.cfg.repo
        if t.id in self._merges or self._runner_gate_closed():
            return False  # already prepared (its verify runs in the background), or Docker is broken
        if not self._merge_slot_free():
            self._lane_held.add(t.id)  # no room yet: it still lands before an overlapping check (merge_lane.py)
            return False
        self._clear_merge_ctx(t.id)  # a merge starting from scratch carries no earlier kept resolution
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
        if any(m.id in c["members"] for c in self._merges.values() for m in members):
            return False  # a member is already part of a prepared merge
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
            base = gitops.base_ref(repo, g.remote, g.work_branch)
            gitops.prepare_workspace(repo, ws, base, None)
            gitops.enable_rerere(ws, paths.rerere_dir(self.cfg.name))
            self._set_merge_ctx(t.id, base=self._base_sha())  # what this merge is prepared on
            return self._merge_from(t, members, ws, 0, remote, {})
        except gitops.GitError as e:
            self.notify(f"{t.id}: auto-merge failed, will retry: {e}", t.id, kind="error")
            return False
        finally:
            if t.id not in self._merges:  # a pending verify still needs the workspace
                shutil.rmtree(ws, ignore_errors=True)

    def _merge_slot_free(self) -> bool:
        """Room to prepare one more merge: fewer than `limits.max_background` pending, and (with one pending)
        the machine is not overloaded. Merges do not count as agents."""
        if self.restart_pending:
            return False  # the new koi merges it
        if not self._merges:
            return True
        if len(self._merges) >= max(1, self.cfg.limits.max_background):
            return False
        try:
            return os.getloadavg()[0] <= 2 * (os.cpu_count() or 1)
        except (OSError, AttributeError):
            return True

    def _merge_ctx(self, tid: str) -> dict:
        """What the keep path needs of a prepared merge: {"base": sha, "kept": bool}. Memory first, else the store
        (it survives a koi restart); {} when unknown."""
        if tid in self._prep_base or tid in self._kept_resolution:
            return {"base": self._prep_base.get(tid), "kept": tid in self._kept_resolution}
        try:
            v = json.loads(self.store.get(f"merge_ctx:{tid}") or "null")
        except ValueError:
            v = None
        return v if isinstance(v, dict) else {}

    def _set_merge_ctx(self, tid: str, base: str | None, kept: bool | None = None) -> None:
        if kept is None:
            kept = tid in self._kept_resolution or bool(self._merge_ctx(tid).get("kept"))
        self._prep_base[tid] = base
        if kept:
            self._kept_resolution.add(tid)
        else:
            self._kept_resolution.discard(tid)
        self.store.set(f"merge_ctx:{tid}", json.dumps({"base": base, "kept": bool(kept)}))

    def _clear_merge_ctx(self, tid: str) -> None:
        self._prep_base.pop(tid, None)
        self._kept_resolution.discard(tid)
        if self.store.get(f"merge_ctx:{tid}"):
            self.store.set(f"merge_ctx:{tid}", None)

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
        return sorted(ids, key=lambda i: (len(i), i))

    def _base_sha(self) -> str | None:
        g = self.cfg.git
        try:
            return gitops.git("rev-parse", gitops.base_ref(self.cfg.repo, g.remote, g.work_branch), cwd=self.cfg.repo)
        except gitops.GitError:
            return None

    def _adopt_ws(self, t: Ticket, ws: Path) -> Path:
        """A resolver's workspace is removed with its run: keep the merge in its own place (`merge-<id>`)."""
        canon = self.cfg.runs_dir / f"merge-{t.id}"
        if ws != canon:
            shutil.rmtree(canon, ignore_errors=True)
            shutil.move(str(ws), str(canon))
        return canon

    def _submit_rules(self, t: Ticket, members: list[Ticket], at: int, ws: Path, remote: str | None,
                      files: list[str], resolved: dict[str, dict]) -> bool:
        """Run the conflict rule commands on the background pool; `poll_background` goes on with the merge.
        False when it cannot (another merge is pending): the caller then runs them synchronously."""
        if t.id in self._merges:
            return False
        name = f"merge-{t.id}"
        ws = self._adopt_ws(t, ws)
        self._merges[t.id] = {"kind": "rules", "ticket": t.id, "ws": ws, "remote": remote, "at": at,
                              "members": [m.id for m in members], "files": files, "resolved": resolved}
        g, runner = self.cfg.git, self.runner
        rules, timeout = g.conflict_rules, g.verify_timeout_min * 60
        if not self.background.submit(
                f"rules:{t.id}", lambda: conflicts.apply_rules(
                    ws, files, rules, lambda w, c, to: runner.run_command(w, c, to, name=name), timeout),
                label="conflict rules", ticket_id=t.id):
            self._merges.pop(t.id, None)
            return False
        for m in members:
            self.board.update(m.id, log="merging: resolving conflicts")
        return True

    def _after_rules(self, t: Ticket, members: list[Ticket], at: int, ws: Path, remote: str | None,
                     resolved: dict[str, dict], files: list[str], rules) -> bool:
        """The rule commands ran in the mid-merge ws: conclude, or resolver, or the programmer."""
        m = members[at]
        if not rules.remaining:
            base_ids = conflicts.base_ticket_ids(ws, files)  # needs MERGE_HEAD: before the merge is concluded
            gitops.conclude_merge(ws)
            self._record_pair(m.id, base_ids, files)
            resolved[m.id] = {"how": "auto", "extra": []}
            self._conflict_event(m.id, "auto", files, ", ".join(sorted({r for _, r in rules.applied})))
            return self._merge_from(t, members, ws, at + 1, remote, resolved)
        if self._resolver_budget_spent(m.id):
            gitops.abort_merge(ws)
            n = self.cfg.limits.max_resolver_runs
            self._unpark_merge(t.id)
            self.store.event("conflict", f"merge conflict in {', '.join(rules.remaining)}: resolver budget "
                                         f"({n}) spent, a human resolves it", m.id)
            self._needs_human(m, f"conflicts in {', '.join(rules.remaining)}; resolver budget {n} of {n} spent")
            return False
        if not self._is_merge_head(t, members):
            if ws.exists():
                gitops.abort_merge(ws)
            self._waiting_turn.add(t.id)  # `_finish_first` resolves it as soon as the merge before it landed
            if not self.store.get(f"merge_wait:{t.id}"):
                self.store.set(f"merge_wait:{t.id}", "1")
                text = (f"conflict in {', '.join(rules.remaining)}: waits for its turn to be resolved "
                        "(resolver only at the head of the merge queue)")
                self.board.update(t.id, log=f"merging: {text}")
                self._decide("merge", "wait", text, t.id)
            return False
        self.store.set(f"merge_wait:{t.id}", None)
        state = self._start_resolver(t, members, at, ws, rules.remaining, resolved)
        if state == "started":
            return False  # the merge goes on in _finish_resolver
        if state == "later":
            if ws.exists():
                gitops.abort_merge(ws)
            self.store.event("conflict", f"merge conflict in {', '.join(rules.remaining)}: resolver "
                                         "cannot start now, will retry", m.id)
            return False
        gitops.abort_merge(ws)
        self._conflict_to_programmer(m, members, at, files)
        return False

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
        return detect.related_first(cmd, rel, detect.parallel_verify(cmd, cpus)), cpus

    def _submit_verify(self, kind: str, t: Ticket, ws: Path, remote: str | None, **ctx) -> bool:
        """Run `verify_command` in ws on the background pool; `poll_background` completes the merge later.
        False when it cannot (another merge is pending): the caller then verifies synchronously."""
        g = self.cfg.git
        if t.id in self._merges and self._merges[t.id]["kind"] != "rules":
            return False
        name = f"merge-{t.id}"
        ws = self._adopt_ws(t, ws)
        members = ctx.pop("members", None) or [t]
        self._merges[t.id] = {"kind": kind, "ticket": t.id, "ws": ws, "remote": remote,
                              "members": [m.id for m in members], "base": self._merge_ctx(t.id).get("base"),
                              "verify_t0": time.monotonic(), **ctx}
        cmd, cpus = self._verify_plan(ws, related=kind == "merge")
        self._merges[t.id].setdefault("related_first", kind == "merge" and self._verify_plan(ws, related=False)[0] != cmd)
        cmd = ctx.get("rerun") or cmd
        timeout = g.verify_timeout_min * 60
        runner = self.runner
        if not self.background.submit(f"merge:{t.id}", lambda: runner.run_command(ws, cmd, timeout, name=name, cpus=cpus),
                                      label=f"{kind} tests", ticket_id=t.id):
            self._merges.pop(t.id, None)
            return False
        for m in members:
            self.board.update(m.id, log="merging: running tests")
        return True

    def _rerun_failed(self, t: Ticket, members: list[Ticket], ctx: dict, output: str) -> bool:
        """Tests failed on the merged code: before anybody is blamed, run only the failed tests once more, alone.
        A test that fails only now and then must not cost a new resolution or send the ticket back."""
        if ctx.get("rerun"):
            return False
        plan = sweep.confirm_command(self.cfg.git.verify_command or "", output, bool(ctx.get("related_first")),
                                     full=self._verify_plan(ctx["ws"], related=False)[0])
        if plan is None:
            return False
        cmd, ids = plan
        if not self._submit_verify("merge", t, ctx["ws"], ctx["remote"], members=members, info=ctx["info"],
                                   resolved=ctx["resolved"], tries=ctx.get("tries", 0),
                                   timings=ctx.get("timings") or {}, rerun=cmd, rerun_ids=ids):
            return False
        self.store.event("merge", f"tests failed on the merge, running them once more: {', '.join(ids)}", t.id)
        return True

    def _note_flaky(self, t: Ticket, ids: list[str]) -> None:
        text = f"passed when run again, so the merge goes on (unreliable test): {', '.join(ids)}"
        self.store.event("merge", text, t.id)
        self.board.update(t.id, log=f"merging: {text}")

    def poll_background(self) -> None:
        """Finish the merge or hotfix whose verify command ended (engine thread; called every tick)."""
        for fin in self.background.poll():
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
                    self._after_rules(t, members, ctx["at"], ws, ctx["remote"], ctx["resolved"], ctx["files"],
                                      fin.result)
                elif ctx["kind"] == "hotfix":
                    code, output = fin.result
                    self._complete_hotfix(t, ws, ctx["remote"], ctx["rel"], ctx["tag"], ctx["version"], code, output)
                else:
                    code, output = fin.result
                    if code == 1 and self._rerun_failed(t, members, ctx, output):
                        continue  # the merge waits for the failed tests alone
                    if code == 0 and ctx.get("rerun"):
                        self._note_flaky(t, ctx["rerun_ids"])
                    now = self._base_sha()
                    if code == 0 and ctx.get("base") and now and now != ctx["base"]:
                        # another merge landed meanwhile: re-merge on the new tip (no AI), reuse or re-run the tests
                        self._remerge(t, members, ws, ctx["info"], ctx["remote"], ctx["resolved"], ctx["base"],
                                      ctx.get("tries", 0))
                    else:
                        self._complete_merge(t, members, ws, ctx["info"], ctx["remote"], ctx["resolved"], code,
                                             output, tries=ctx.get("tries", 0),
                                             timings={**(ctx.get("timings") or {}),
                                                      "verify": time.monotonic() - ctx.get("verify_t0", time.monotonic())})
            except gitops.GitError as e:
                self.notify(f"{ctx['ticket']}: auto-merge failed, will retry: {e}", ctx["ticket"], kind="error")
            except Exception as e:  # noqa: BLE001 - one bad merge must not stop the loop
                self.store.event("merge_error", f"finishing the merge failed: {e}", ctx["ticket"])
            finally:
                if ctx["ticket"] not in self._merges:  # a retry (merge again) may have started a new one
                    shutil.rmtree(ws, ignore_errors=True)

    def background_state(self) -> list[dict]:
        """What runs in the background, for state.json (so koi is not reported as idle or stopped)."""
        checks = [{"kind": "check", "ticket": tid, "state": "running the full check"} for tid in sorted(self._checks)]
        merges = [{"kind": c["kind"], "ticket": c["ticket"],
                   "state": "resolving conflicts" if c["kind"] == "rules" else "running tests"}
                  for c in self._merges.values()]
        landing = [{"kind": "landing", "ticket": self._landing, "state": "pushing to the base branch"}] \
            if self._landing else []
        return merges + landing + checks

    def merges_under_test(self) -> bool:
        return bool(self._merges or self._landing)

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
