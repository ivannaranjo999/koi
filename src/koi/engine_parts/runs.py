"""Run lifecycle of Engine: check runs, finish a run, follow-ups, brain staging, cleanup."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from koi import agent_output, autoideas
from koi import brain as brain_mod
from koi import executors, mcp_usage, gitops, human_actions, mount_copy, ops, paths
from koi import runners as runners_mod
from koi.board import BrokenTicketError, Ticket
from koi.executors import Usage
from koi.runners import RunSpec
from koi.engine_parts.common import BUILD_ROLES, LIMIT_TEXT, MAX_HOST_RESTARTS, _now, _tail, read_result


class RunsMixin:
    def check_runs(self) -> None:
        timeout = dt.timedelta(minutes=self.cfg.limits.run_timeout_min)
        now = dt.datetime.now(dt.timezone.utc)
        for run in self.store.active_runs():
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
            run["id"], ended_at=_now(), cost_usd=stats.cost_usd, input_tokens=stats.input_tokens,
            output_tokens=stats.output_tokens, cache_read_tokens=stats.cache_read_tokens,
            num_turns=stats.num_turns, session_id=stats.session_id,
            summary=str(result.get("summary") or stats.text)[:500],
        )
        self._record_mcp_usage(run, workdir, stats)
        try:
            t = self.board.get(tid)
        except KeyError:
            self.store.update_run(run["id"], status="failed", outcome="ticket_missing")
            self._cleanup(run)
            return
        except BrokenTicketError as e:
            # The ticket file was broken (e.g. hand-edited) while its agent ran. Without its header there
            # is no branch to harvest or status to move, so fail the run and tell the user once.
            self.store.update_run(run["id"], status="failed", outcome="ticket_broken")
            self.notify(f"{tid}: run {run['id']} ({role}) ended but the ticket file is broken: {e}. "
                        "Fix the file and `koi retry` it.", tid, kind="error")
            self._cleanup(run)
            return

        if role == "resolver":  # merge-conflict resolver: no branch, no handoff; the merge goes on
            try:
                self._finish_resolver(run, t, stats, result, interrupted, timed_out, lost)
            finally:
                self._cleanup(run)
            return

        # Keep any code the agent wrote, whatever happened.
        repo = workdir / "repo"
        branch = t.meta.get("branch")
        start_head = ""  # the branch tip this run started from (before its harvest), for the progress check
        if role in BUILD_ROLES and branch and repo.exists():
            try:
                start_head = gitops.git("rev-parse", "--verify", "-q", f"refs/heads/{branch}",
                                        cwd=self.cfg.repo, check=False).strip() \
                    or gitops.git("rev-parse", "--verify", "-q", self._base_ref(t), cwd=self.cfg.repo, check=False).strip()
            except gitops.GitError:
                start_head = ""
            try:
                gitops.commit_leftovers(repo, f"{tid}: work in progress ({role}, run {run['id']})")
                gitops.harvest(self.cfg.repo, repo, branch)
            except gitops.GitError as e:
                self.notify(f"{tid}: could not save branch {branch}: {e}", tid, kind="error")

        handoff = out / "handoff.md"
        if handoff.exists() and handoff.read_text().strip():
            self.board.add_handoff(tid, role, handoff.read_text())

        if stats.api_error in ("no_credential", "authentication_failed", "invalid_credential") or (
                stats.is_error and "not logged in" in stats.text.lower()):
            self.store.update_run(run["id"], status="interrupted", outcome="no_credential")
            self.board.update(tid, log=f"{role}: run {run['id']} could not log in to Claude")
            self.store.set("paused", "1")
            need = "ANTHROPIC_API_KEY" if self.cfg.billing.mode == "api" else "CLAUDE_CODE_OAUTH_TOKEN (run `claude setup-token`)"
            self.notify(f"Agents can't log in to Claude. koi is paused. Add {need} to {paths.secrets_env()} "
                        f"(or {self.cfg.env_path} for this project only), "
                        "restart koi and run `koi resume`.", kind="error")
            self._cleanup(run)
            return

        if lost and not timed_out and not self._lost_too_often(tid, role):
            self.store.update_run(run["id"], status="interrupted", outcome="host_restart")
            self.board.update(tid, log=f"{role}: run {run['id']} interrupted (machine or container stopped)")
            self.store.event("run_interrupted", f"{role} run {run['id']}: machine or container stopped", tid)
            self.notify(f"{tid}: {role} run {run['id']} was interrupted (machine or container stopped); "
                        "it will restart.", tid, kind="interrupted", push=False)
            self._cleanup(run)
            return

        if lost and not timed_out:  # lost again and again: still the machine's fault, not the model's
            self.store.update_run(run["id"], status="failed", outcome="host_restart")
            self._infra_fail(t, role, f"run killed from outside {MAX_HOST_RESTARTS} times (machine or container stopped)")
            self._cleanup(run)
            return

        limit_hit = stats.is_error and (LIMIT_TEXT.search(stats.text) or LIMIT_TEXT.search(_tail(out / "stderr.log")))
        if interrupted or limit_hit:
            self.store.update_run(run["id"], status="interrupted", outcome="limit" if limit_hit else "stopped")
            self.board.update(tid, log=f"{role}: run {run['id']} interrupted ({'usage limit' if limit_hit else 'stopped'})")
            if limit_hit:
                gate = self.budget.gate(fresh=True)
                self._pause_for(f"usage limit hit ({gate.reason})", gate.resume_at, gate)
            self._cleanup(run)
            return

        ok = not stats.is_error and result.get("status") == "success"
        bad_tickets = agent_output.check_tickets(out) if ok and (role == "planner" or (role == "builder" and t.status == "backlog")) else None
        if bad_tickets:
            ok = False
        out_of_turns = False
        if not ok and not timed_out and stats.subtype == "error_max_turns":
            out_of_turns = self._out_of_turns(t, role, run, stats, out, repo, handoff, start_head)
            if out_of_turns is True:
                self._cleanup(run)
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
        self.store.event("run_finished", f"{role} run {run['id']}: {outcome} (${stats.cost_usd:.2f})", tid)

        if t.meta.get("infra_failures"):
            self.board.update(t.id, infra_failures=0)
        try:
            self._record_human_actions(t, role, result)
            self._file_followups(run["id"], result)
            if result.get("status") == "needs_human":
                qs = result.get("questions") or []
                why = f"{role} has questions: " + "; ".join(map(str, qs)) if qs else f"{role} needs a decision"
                if role == "planner" or result.get("human_only"):
                    self._needs_human(t, why)
                else:
                    self._replan(t, why)
            elif not ok:
                self._fail(t, role, reason)
            else:
                if t.meta.get("continuations") or t.meta.get("stalled"):
                    self.board.update(tid, continuations=0, stalled=0)  # a passing stage starts the next one fresh
                self.stage_brain(tid, out / "brain", role)
                stage = self._stage(t)
                if role == "builder":
                    self._after_builder(t, result, workdir, run["id"])
                elif role in BUILD_ROLES:
                    self._after_coding(t, result, workdir, run["id"])
                elif role == "planner":
                    self._after_planner(t, result, workdir)
                elif role == "reviewer":
                    self._after_reviewer(t, result, workdir)
                elif role == "tester":
                    self._after_tester(t, result, workdir)
                else:
                    self._after_custom(t, result, stage)
        except Exception as e:  # T-376: a finished run is never dropped; a person decides
            self._finish_error(t, role, run, e)
        finally:
            self._cleanup(run)

    def _finish_error(self, t: Ticket, role: str, run: dict, e: Exception) -> None:
        """koi failed while processing a finished run: keep the run, say why, hand the ticket to a person."""
        why = f"koi could not process {role} run {run['id']}: {type(e).__name__}: {e}"
        self.store.update_run(run["id"], outcome="finish_error")
        self.store.event("finish_error", why, t.id)
        self._decide("finish_error", "human", why, t.id)
        try:
            self._needs_human(self.board.get(t.id), why)
        except Exception as e2:  # never silent: `koi why` shows it
            self.store.event("finish_error", f"could not hand {t.id} to a person: {type(e2).__name__}: {e2}", t.id)

    def _file_followups(self, run_id: int, result: dict) -> None:
        """File the run's `followups` as autogenerated ideas. Never changes the ticket, never fails the run."""
        try:
            for e in autoideas.normalize_followups(result.get("followups")):
                self.file_idea(autoideas.followup_finding(e, run_id))
        except Exception:
            pass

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
                self.notify(text, t.id, kind="human_action")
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
        self.runner.cleanup(run["handle"] or "")
        workdir = Path(run["workdir"] or "")
        if run["workdir"]:  # `data` and `repo` hold copies of real data (T-419)
            mount_copy.remove_run_copies(workdir, ("data", "repo", "home"))
