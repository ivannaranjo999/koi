"""Run lifecycle of Engine: check runs, finish a run, follow-ups, brain staging, cleanup."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any
from koi import agent_output, autoideas
from koi import brain as brain_mod
from koi import executors, mcp_usage, gitops, human_actions, mount_copy, ops, paths, push_text, rule_proposals, run_folders, run_recovery, skill_runs
from koi import runners as runners_mod
from koi.board import BrokenTicketError, Ticket
from koi.executors import Usage
from koi.executors.credentials import login_help
from koi.runners import RunSpec
from koi.engine_parts.common import BUILD_ROLES, MAX_HOST_RESTARTS, PLAN_ROLES, RUN_COPIES, _now, limit_hit, read_result




class RunsMixin:
    _copies_swept = False  # sweep_run_copies ran in this process
    _finishing: run_recovery.Finishing | None = None  # the run whose result is being processed

    def check_runs(self) -> None:
        timeout = dt.timedelta(minutes=self.cfg.limits.run_timeout_min)
        now = dt.datetime.now(dt.timezone.utc)
        for run in self.store.active_runs():
            if not run["handle"]:
                run_recovery.end_cut_start(self, run)
                continue
            workdir = Path(run["workdir"] or ".")
            state = self.runner.poll(run["handle"], workdir)
            if state.running:
                if now - dt.datetime.fromisoformat(run["started_at"]) > timeout:
                    self.runner.stop(run["handle"])
                    self.finish_run(run, timed_out=True)
                    self._integrate_pending(run["ticket_id"])
                continue
            # The wrapper script always writes out/exit_code when claude ends. No exit code and no
            # result means the run was killed from outside (reboot, docker stop): not the agent's fault.
            lost = runners_mod.read_exit_code(workdir) is None and not read_result(workdir / "out")
            self.finish_run(run, lost=lost)
            self._integrate_pending(run["ticket_id"])

    def _lost_too_often(self, tid: str, role: str) -> bool:
        streak = 0
        for r in self.store.runs(tid):
            if r["status"] == "running" or r["role"] != role:
                continue
            if r["outcome"] != "host_restart":
                break
            streak += 1
        return streak >= MAX_HOST_RESTARTS

    def _record_mcp_usage(self, run, workdir: Path, stats) -> None:
        """Store per-server turns and (claude only) per-tool MCP calls; never fails the run."""
        try:
            if not self.store.mcp_for_run(run["id"])["servers"]:
                return
            self.store.set_mcp_turns(run["id"], stats.num_turns)
            if run["tool"] == "claude":
                calls = mcp_usage.parse_calls(workdir / "out" / "stream.jsonl")
                self.store.add_mcp_calls(run["id"], [
                    (srv, tool, c.calls, c.errors, c.result_tokens, c.duration_ms) for (srv, tool), c in calls.items()])
        except Exception as e:
            self.store.event("mcp_usage_error", f"run {run['id']}: {e}", run["ticket_id"])

    def finish_run(self, run, interrupted: bool = False, timed_out: bool = False, lost: bool = False) -> None:
        """Process an ended run. Its repo copy and home are removed on every ending, also after an error (T-399)."""
        try:
            with self._holding_person():  # a person may close the ticket while its run is processed
                self._process_run(run, interrupted, timed_out, lost)
        except Exception as e:  # T-376: a finished run is never dropped
            self._finish_error(run, e)
        finally:
            self._finishing = self.board.handoff_twin = None
        # Not reached when koi is being killed, or its database failed: the next check or start goes on with the run
        # (`koi.run_recovery`), and needs the copy because the agent's work may not be saved yet.
        if self.store.run(run["id"])["status"] != "running":
            run_recovery.forget(self.store, run["id"])
            self._cleanup(run)

    def _once(self, step: str, do) -> Any:
        """Do one step of finishing a run, unless koi did it before it was killed (`run_recovery.Finishing`)."""
        return self._finishing.once(step, do) if self._finishing else do()

    def _process_run(self, run, interrupted: bool, timed_out: bool, lost: bool) -> None:
        workdir = Path(run["workdir"])
        out, role, tid = workdir / "out", run["role"], run["ticket_id"]
        executor = executors.get(run["tool"])
        if not timed_out and not interrupted:
            try:  # the executor's own wrap-up (the command executor writes handoff.md and result.json)
                executor.finish(RunSpec(run_id=run["id"], ticket_id=tid, role=role, model=run["model"], workdir=workdir,
                                        tools=[], max_turns=0, tool=executor.name))
            except Exception as e:
                self.store.event("executor_error", f"{executor.name} finish failed: {e}", tid)
        stats = executor.parse_usage(workdir) or Usage()
        result = read_result(out)
        self.store.update_run(
            run["id"], ended_at=run["ended_at"] or _now(), **run_recovery.usage_fields(stats),
            summary=str(result.get("summary") or stats.text)[:500],
        )
        self._record_mcp_usage(run, workdir, stats)
        skill_runs.ended(self.store, run, workdir)
        try:
            t = self.board.get(tid)
        except KeyError:
            self.store.update_run(run["id"], status="failed", outcome="ticket_missing")
            return
        except BrokenTicketError as e:
            # The ticket file was broken (e.g. hand-edited) while its agent ran. Without its header there
            # is no branch to harvest or status to move, so fail the run and tell the user once.
            self.store.update_run(run["id"], status="failed", outcome="ticket_broken")
            self.notify(f"{tid}: run {run['id']} ({role}) ended but the ticket file is broken: {e}. "
                        "Fix the file and `koi retry` it.", tid, kind="error")
            return

        self._finishing = run_recovery.Finishing(self.store, self.board, run, t, {
            "interrupted": interrupted, "timed_out": timed_out, "lost": lost})
        self.board.handoff_twin = self._finishing.handoff
        if role == "resolver":  # merge-conflict resolver: no branch, no handoff; the merge goes on
            self._finish_resolver(run, t, stats, result, interrupted, timed_out, lost)
            return

        # Keep any code the agent wrote, whatever happened.
        repo = workdir / "repo"
        branch = t.meta.get("branch")
        start_head = ""  # the branch tip this run started from (before its harvest), for the progress check
        if role in BUILD_ROLES and branch and repo.exists():
            start_head = self._once("start_head", lambda: self._start_head(t, branch))
            self._once("saved", lambda: self._save_work(run, branch))

        handoff = out / "handoff.md"
        if handoff.exists() and handoff.read_text().strip():
            self.board.add_handoff(tid, role, handoff.read_text())

        if stats.api_error in ("no_credential", "authentication_failed", "invalid_credential") or (
                stats.is_error and "not logged in" in stats.text.lower()):
            self.store.update_run(run["id"], status="interrupted", outcome="no_credential")
            who, fix = login_help(run["tool"] or "claude", self.cfg.billing.mode,
                                  f"{paths.secrets_env()} (or {self.cfg.env_path} for this project only)")
            self.board.update(tid, log=f"{role}: run {run['id']} could not log in to {who}")
            self.store.set("paused", "1")
            self.notify(f"Agents can't log in to {who}. koi is paused. {fix}, restart koi and run `koi resume`.",
                        kind="error", short=push_text.login_failed(who, fix))
            return

        hit = limit_hit(stats, out)
        down = not (interrupted or timed_out or lost) and self._once(
            "service", lambda: self._service_outage(run, stats, result, hit))
        if (why := self._person_stop(tid)) and not hit:  # read again: saving the work took a moment
            self._finish_held_run(run, t, stats, result, why, ended=not (interrupted or timed_out or lost or down))
            return

        if lost and not timed_out and not self._lost_too_often(tid, role):
            run_recovery.end_interrupted(self, run, "host_restart", "was interrupted (machine or container stopped)",
                                         "It will restart.")
            return

        if lost and not timed_out:  # lost again and again: still the machine's fault, not the model's
            self.store.update_run(run["id"], status="failed", outcome="host_restart")
            self._infra_fail(t, role, f"run killed from outside {MAX_HOST_RESTARTS} times (machine or container stopped)")
            return

        if interrupted or hit or down:
            outcome, why = ("limit", "usage limit") if hit else ("outage", "AI service outage") if down else ("stopped", "stopped")
            self.store.update_run(run["id"], status="interrupted", outcome=outcome)
            self.board.update(tid, log=f"{role}: run {run['id']} interrupted ({why})")
            if hit:
                self._pause_on_limit(stats, run["tool"])
            return

        ok = not stats.is_error and result.get("status") == "success"
        bad_tickets = agent_output.check_tickets(out) if ok and (role in PLAN_ROLES or (role == "builder" and t.origin == "backlog")) else None
        if bad_tickets:
            ok = False
        out_of_turns = False
        if not ok and not timed_out and stats.subtype == "error_max_turns":
            out_of_turns = self._once("out_of_turns", lambda: self._out_of_turns(  # its answer resets what it counts
                t, role, run, stats, out, repo, handoff, start_head))
            if out_of_turns is True:
                return
            # a reason: no progress, fall through to the normal failure path (keep the run's own result)
        if bad_tickets:
            outcome, reason = "bad_output", f"{role} wrote unreadable ticket files: {bad_tickets}"
        elif timed_out:
            outcome, reason = "timeout", f"timed out after {self.cfg.limits.run_timeout_min} min"
        elif not result:
            outcome, reason = "no_result", f"no result.json ({stats.subtype or 'no output'})"
        else:
            outcome, reason = str(result.get("status")), str(result.get("summary") or "")
        if out_of_turns:
            outcome, reason = "max_turns", str(out_of_turns)
        self.store.update_run(run["id"], status="finished" if ok else "failed", outcome=outcome)
        run_recovery.finished_event(self, run, outcome, stats)

        if t.meta.get("infra_failures"):
            self.board.update(t.id, infra_failures=0)
        self._record_extras(run, t, result)
        if (role == "planner" and (ok or result.get("status") == "needs_human")
                and self._planner_questions(t, result)):
            pass  # the ticket waits for an answer, or goes on with the planner's defaults
        elif result.get("status") == "needs_human":
            qs = result.get("questions") or []
            why = f"{role} has questions: " + "; ".join(map(str, qs)) if qs else f"{role} needs a decision"
            if role in PLAN_ROLES or result.get("human_only"):
                self._needs_human(t, why)
            else:
                self._replan(t, why)
        elif not ok:
            self._fail(t, role, reason)
        else:
            if t.meta.get("continuations") or t.meta.get("stalled"):
                self.board.update(tid, continuations=0, stalled=0)  # a passing stage starts the next one fresh
            self._once("brain", lambda: self.stage_brain(tid, out / "brain", role))
            stage = self._stage(t)
            if role == "builder":
                self._after_builder(t, result, workdir, run["id"])
            elif role in BUILD_ROLES:
                self._after_coding(t, result, workdir, run["id"])
            elif role == "planner":
                self._after_planner(t, result, workdir)
            elif role == "architect":
                self._after_architect(t, result, workdir, run["id"])
            elif role == "reviewer":
                self._after_reviewer(t, result, workdir)
            elif role == "tester":
                self._after_tester(t, result, workdir)
            else:
                self._after_custom(t, result, stage)

    def _start_head(self, t: Ticket, branch: str) -> str:
        """The tip of the ticket's branch, or of its base when it has no commits yet."""
        try:
            return gitops.git("rev-parse", "--verify", "-q", f"refs/heads/{branch}", cwd=self.cfg.repo, check=False).strip() \
                or gitops.git("rev-parse", "--verify", "-q", self._base_ref(t), cwd=self.cfg.repo, check=False).strip()
        except gitops.GitError:
            return ""

    def _record_extras(self, run, t: Ticket, result: dict) -> None:
        """What a result asks for besides the ticket's next step."""
        self._once("human_actions", lambda: self._record_human_actions(t, run["role"], result))
        self._record_data_paths(run["id"], t.id, run["role"], result)  # always: a kill also ends its background job
        self._once("followups", lambda: self._file_followups(run["id"], result))
        self._once("rules", lambda: self._record_rule_proposals(t.id, run["role"], result))

    def _save_work(self, run, branch: str) -> None:
        """Commit what the agent left and copy its branch into the host repo."""
        repo, tid = Path(run["workdir"]) / "repo", run["ticket_id"]
        try:
            gitops.commit_leftovers(repo, f"{tid}: work in progress ({run['role']}, run {run['id']})")
            gitops.harvest(self.cfg.repo, repo, branch)
        except gitops.GitError as e:
            self.notify(f"{tid}: could not save branch {branch}: {e}", tid, kind="error")

    def _finish_error(self, run, e: Exception) -> None:
        """koi failed while processing an ended run: save its work, say why, hand the ticket to a person."""
        tid, role = run["ticket_id"], run["role"]
        why = f"koi could not process {role} run {run['id']}: {type(e).__name__}: {e}"
        self.store.event("finish_error", why, tid)
        t = None
        try:
            t = self.board.get(tid)
        except Exception as e2:
            self.store.event("finish_error", f"could not read {tid}: {type(e2).__name__}: {e2}", tid)
        fields = {"outcome": "finish_error"}
        if self.store.run(run["id"])["status"] == "running":  # failed early: the branch may not be saved yet
            branch = t.meta.get("branch") if t else None
            if role in BUILD_ROLES and branch and run["workdir"] and (Path(run["workdir"]) / "repo").exists():
                self._save_work(run, branch)
            fields.update(status="failed", ended_at=_now())
        self.store.update_run(run["id"], **fields)
        self._decide("finish_error", "human" if role != "resolver" else "retry", why, tid)
        try:
            if t and role == "resolver":  # the ticket stays ready to merge: a failed try, the merge is retried
                self._resolver_failed(t, why, retry=False)
            elif t and self._person_holds(t):  # closed or paused by a person: it stays there
                self.notify(f"{tid}: {why}", tid, kind="error")
            elif t:
                self._needs_human(t, why)
        except Exception as e2:  # never silent: `koi why` shows it
            self.store.event("finish_error", f"could not hand {tid} to a person: {type(e2).__name__}: {e2}", tid)

    def _file_followups(self, run_id: int, result: dict) -> None:
        """File the run's `followups` as autogenerated ideas. Never changes the ticket, never fails the run."""
        try:
            self.file_ideas([autoideas.followup_finding(e, run_id)
                             for e in autoideas.normalize_followups(result.get("followups"))])
        except Exception:
            pass

    def _record_rule_proposals(self, tid: str, role: str, result: dict) -> None:
        """Store the house rules the run proposes and notify each new one. Never fails the run."""
        try:
            for p in rule_proposals.record(self.cfg, self.store, tid, role, result.get("house_rules_proposed")):
                self.notify(rule_proposals.message(p), tid, kind="human_action", short=push_text.house_rule(
                    p["ticket"], p["id"], p["text"], *rule_proposals.commands(p["id"])))
        except Exception as e:
            self.store.event("house_rules_error", f"could not record proposed house rules: {e}", tid)

    def _record_human_actions(self, t: Ticket, role: str, result: dict) -> None:
        """Store the run's `human_actions`, log and notify each new one. Never fails the run."""
        try:
            new = human_actions.normalize(result.get("human_actions"), role)
            if not new:
                return
            allv, added, merged = human_actions.merge(self.board.get(t.id), new)
            if not added and not merged:
                return
            lines = [f"{role}: needs you: " + "; ".join(human_actions.describe(a) for a in added)] if added else []
            for a, r in merged:  # same as an open action: logged only, no notification and no new id
                lines.append(f"{a['id']} also needed by {r}" if r else f"{a['id']} now blocking")
                self.store.event("human_action_merged", lines[-1], t.id)
            self.board.update(t.id, human_actions=allv, log="; ".join(lines))
            for a in added:
                self.store.event("human_action", f"{a['id']} {a['what']}", t.id)
                text = f"{t.id} “{t.title}”: {role} needs you to do something{' (blocks done)' if a['blocking'] else ''}: {a['what']}"
                for label in ("why", "how"):
                    if a.get(label):
                        text += f"\n{label.capitalize()}: {a[label]}"
                self.notify(text, t.id, kind="human_action",
                            short=push_text.human_action(t.id, a["what"], a.get("how") or ""))
        except Exception as e:
            self.store.event("human_action_error", f"could not record human_actions: {e}", t.id)

    def _blocking_why(self, tid: str) -> str | None:
        try:
            b = human_actions.blocking_open(self.board.get(tid))
        except (KeyError, BrokenTicketError):
            return None
        return f"blocking human action open: {b[0].get('what', '')}" if b else None

    def _integrate_pending(self, tid: str) -> None:
        """A merge skipped this ticket while its agent ran: update its branch now. Never fails the run."""
        if tid not in json.loads(self.store.get("integrate_pending") or "[]"):
            return
        try:
            self.integrate_early(only=[tid], wait=False)
        except Exception as e:
            self.store.event("integrate_error", f"updating the branch after the run failed: {e}", tid)

    def stage_brain(self, tid: str, out_brain: Path, role: str = "") -> None:
        """Keep a successful run's brain notes until the ticket merges. Never fails the run."""
        if not self.cfg.brain.enabled:
            return
        splits: list[str] = []
        try:
            staged, problems, unstaged = brain_mod.stage(
                out_brain, self.cfg.brain_pending_dir / tid, self.cfg.brain.max_note_lines,
                self.cfg.brain.append_only, brain_dir=self.cfg.brain_dir, splits=splits)
        except Exception as e:
            self.store.event("brain_error", f"could not stage brain notes: {e}", tid)
            return
        for sp in splits:
            note = sp.split(":", 1)[0]
            self.store.event("brain_split", sp, tid)
            self.store.decision("brain_split", f"split {note}",
                                f"over the {self.cfg.brain.max_note_lines}-line limit: {sp.split(': ', 1)[1]}", tid)
        if staged:
            self.store.event("brain_staged", "brain notes staged: " + ", ".join(staged), tid)
        if unstaged:
            self.store.event("brain_unstaged", "brain notes un-staged: " + ", ".join(unstaged), tid)
        if problems:
            self.store.event("brain_rejected", "; ".join(problems)[:1000], tid)
        if not staged and not unstaged and role in BUILD_ROLES:
            self.store.event("brain_not_updated", f"{role} run staged no brain notes", tid)

    def apply_brain(self, t: Ticket) -> None:
        """After a merge: apply the ticket's staged notes and log it. Never blocks the merge."""
        ops.apply_brain(self.cfg, self.store, t)
        self.brain_housekeeping()

    def _cleanup(self, run) -> None:
        try:
            self.runner.cleanup(run["handle"] or "")
        except Exception as e:  # e.g. Docker is gone: the copies are removed all the same
            self.store.event("cleanup_error", f"run {run['id']}: {type(e).__name__}: {e}", run["ticket_id"])
        if run["workdir"]:  # `data` and `repo` hold copies of real data (T-419)
            mount_copy.remove_run_copies(Path(run["workdir"]), RUN_COPIES)

    def sweep_run_copies(self) -> None:
        """Once per process (first tick): finish the runs koi was killed on, which need their copies, then remove the
        copies left by runs that ended without their cleanup. Only folders of runs this store knows, not running."""
        if self._copies_swept:
            return
        self._copies_swept = True
        try:
            run_recovery.go_on(self)
            removed = []
            for d, run in run_folders.ended(self.cfg.runs_dir, self.store.run):
                if not any((d / sub).exists() for sub in RUN_COPIES):
                    continue
                mount_copy.remove_run_copies(d, RUN_COPIES)
                removed.append(str(run["id"]))
            if removed:
                self.store.event("run_copies_removed", "removed leftover repo copies of ended runs: " + ", ".join(removed))
        except Exception as e:  # housekeeping never stops the loop
            self.store.event("cleanup_error", f"leftover run copies: {type(e).__name__}: {e}")
