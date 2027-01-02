"""Merge-conflict resolver of Engine: park a merge, start the resolver agent, check and finish its work."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from koi import container_limits, fixed_values, image_prompt, outage, role_defaults, small_changes, times, verify_env
from koi import budget as budget_mod
from koi import (
    conflicts, effort as effort_mod, gitops, house_rules, local_ai, package_cache, prompts, run_recovery,
    gitmerge, gitcore,
)
from koi.executors import Usage, credentials
from koi.board import BrokenTicketError, Ticket
from koi.config_models import TIERS
from koi.config_models import shown
from koi.engine_parts.common import RESOLVER_TRIES, _now, limit_hit
from koi.runners import RunSpec


class ResolverMixin:
    # ------------------------------------------------------ merge conflicts
    def _conflict_event(self, tid: str, how: str, files: list[str], detail: str = "") -> None:
        """One `conflict` event per resolution: how=auto|resolver|builder (+ files, cost, …) for reports."""
        self.store.event("conflict", f"resolution={how} files={','.join(files)}" + (f" {detail}" if detail else ""),
                         tid)

    def _conflict_to_builder(self, m: Ticket, members: list[Ticket], at: int, files: list[str]) -> None:
        """Step d: today's handoff to the builder (or uiux) to rebase. Counts in `conflicts`, never in `bounces`."""
        tries = int(json.loads(self.store.get(f"resolver:{m.id}") or "{}").get("tries") or 0)
        self.store.set(f"resolver:{m.id}", None)
        before = (f"\nIt was merged after {', '.join(x.id for x in members[:at])} (they ship together), "
                  "so the conflict may be with their changes.\n") if at else ""
        tried = (f"\nkoi's conflict resolver tried {tries}x and could not resolve it safely.\n") if tries else ""
        self._rebase_handoff(m, files, before + tried)
        self._conflict_event(m.id, "builder", files, f"resolver_tries={tries}")
        self._conflict(self.board.get(m.id), "merge conflict with the base branch")

    def _rebase_handoff(self, m: Ticket, files: list[str], notes: str = "") -> None:
        """Tell the builder (or uiux) which files conflict and how to rebase."""
        g = self.cfg.git
        self.board.add_handoff(m.id, "coordinator", (
            f"# {m.id} · coordinator\n## Merge conflict\nThe branch no longer merges into "
            f"{g.work_branch}. Conflicting files:\n" + "\n".join(files) + f"\n{notes}\n## Next step\n"
            f"Rebase onto {g.work_branch} (in your workspace that branch is called `origin/main`): run `git rebase origin/main`, resolve the conflicts keeping both sides' intent, run "
            f"{prompts.RELATED_TESTS} and commit.\n"))

    def _resolver_blocker(self, active: list | None = None) -> str | None:
        """Why a conflict resolver cannot start now (off, paused, no free slot, budget), or None when it can."""
        if not self.cfg.enabled:
            return "the project is switched off (project.enabled)"
        active = self.store.active_runs() if active is None else active
        own_caps = self._tool_unmetered(self.cfg.tool)  # not claude: a usage pause is not its pause
        if self.store.get("paused") == "1" or (self.usage_paused() and not own_caps):
            until = self.paused_until()
            return f"paused until {times.token(until)}" if until else "paused"
        if sum(r["role"] == "resolver" for r in active) >= fixed_values.MAX_RESOLVERS:
            return "no free resolver slot"
        if until := self._service_until(self.cfg.tool):
            return f"{outage.text(self.cfg.tool)}, next try at {times.token(until)}"
        gate = budget_mod.tool_gate(self.cfg, self.store, self.cfg.tool) if own_caps \
            else self.budget.gate()
        if min(self.cfg.billing.max_parallel, gate.allowed) - len(active) <= 0:
            return "no free slot or budget"
        if self.global_free is not None and self.global_free() <= 0:
            return "no free slot (max_agents_total)"
        return None

    def _park_merge(self, t: Ticket, why: str) -> None:
        """Park a merge that waits for the resolver: it frees the merge slot, the others go on. Logged once."""
        first = t.id not in self._parked_merge
        self._parked_merge[t.id] = {"why": why}
        self.store.set(f"merge_parked:{t.id}", json.dumps({"why": why}))  # for `koi status` (another process)
        if first:
            text = f"waiting for the conflict resolver ({why}); other ready tickets merge meanwhile"
            self.board.update(t.id, log=f"merge parked: {text}")
            self._decide("merge", "parked", text, t.id)

    def _unpark_merge(self, ticket_id: str) -> None:
        if self._parked_merge.pop(ticket_id, None) is not None or self.store.get(f"merge_parked:{ticket_id}"):
            self.store.set(f"merge_parked:{ticket_id}", None)

    def _start_resolver(self, t: Ticket, members: list[Ticket], at: int, ws: Path, files: list[str]) -> str:
        """Start a resolver run IN the mid-merge ws (moved into the run's repo/). Returns "started", "later"
        (paused, no free slot: the merge is retried later) or "exhausted" (tries used up: the builder)."""
        m = members[at]
        key = f"resolver:{m.id}"
        tries = int(json.loads(self.store.get(key) or "{}").get("tries") or 0)
        if tries >= RESOLVER_TRIES:
            return "exhausted"
        active = self.store.active_runs()
        if (why := self._resolver_blocker(active)):
            self._park_merge(t, why)
            return "later"
        local_model, local_env, local_secrets = local_ai.run_settings(self.cfg, self.cfg.tool)
        model = self._resolver_model(m, tries)
        if local_model and model not in self.cfg.models.tools.get(self.cfg.tool, {}).values():
            model = local_model
        label = shown(model, self.cfg.tool)
        effort = self._effort(m, "resolver", self.cfg.tool, escalated=tries > 0)
        run_id = self.store.add_run(m.id, "resolver", label, tool=self.cfg.tool, effort=effort)
        self._count_resolver_run(m.id, started=run_id)  # toward MAX_RESOLVER_RUNS, but not an outage
        workdir = self.cfg.runs_dir / f"{run_id:05d}-{m.id}-resolver"
        self.store.update_run(run_id, workdir=str(workdir))  # no handle yet, as in `start_run`
        try:
            for sub in ("ctx", "out", "home"):
                (workdir / sub).mkdir(parents=True, exist_ok=True)
            ctx = workdir / "ctx"
            pre = conflicts.snapshot(ws, files)
            theirs = gitops.git("rev-parse", "MERGE_HEAD", cwd=ws)
            (ctx / "conflicts.md").write_text(conflicts.hunks_markdown(ws, files))
            base_ids = conflicts.base_ticket_ids(ws, files)
            (ctx / "tickets.md").write_text(self._resolver_tickets(m, base_ids))
            shutil.move(str(ws), str(workdir / "repo"))
            spec = RunSpec(
                run_id=run_id, ticket_id=m.id, role="resolver", model=model, workdir=workdir,
                tools=self.cfg.roles["resolver"].tools, max_turns=role_defaults.turns("resolver"), tool=self.cfg.tool,
                effort=effort_mod.flag(effort),
                max_budget_usd=self.budget.run_budget_usd(m.id),
                secret_env=credentials.secret_env(self.cfg.tool, self.cfg.billing.mode) + local_secrets,
                auth_files=[(str(h), r) for h, r in credentials.auth_files(self.cfg.tool)],
                env={**self._agent_env(m.id, "resolver", self._identity([m])[0]), **local_env},
                package_cache=package_cache.for_run(self.cfg),
            )
            root = self.runner.agent_root(spec)
            spec.project_env = verify_env.for_run(self.cfg, f"{root}/repo", (*spec.env, *spec.secret_env))
            (ctx / "system.md").write_text(prompts.system_prompt("resolver", self.cfg.roles_dir))
            has_rules = house_rules.for_run(self.cfg, ctx, lambda kind, msg: self.store.event(kind, msg, m.id))
            small = small_changes.for_run(self.cfg, workdir / "repo", "resolver", None,
                                          lambda kind, msg: self.store.event(kind, msg, m.id))
            image_tools = "" if small else image_prompt.with_tools(self.cfg)
            (ctx / "prompt.md").write_text(prompts.resolver_prompt(m.id, root, files, self.cfg.commands.verify,
                                                                   house_rules=has_rules,
                                                                   project_env=list(spec.project_env),
                                                                   small_changes=small, image_tools=image_tools,
                                                                   limits=container_limits.prompt_line(self.cfg.runner)))
            self.store.set(key, json.dumps({
                "tries": tries, "run": run_id, "trigger": t.id, "members": [x.id for x in members], "at": at,
                "files": files, "theirs": theirs, "base_ids": base_ids, "pre": pre}))
            handle = self.runner.start(spec)
        except Exception as e:
            self.store.update_run(run_id, status="failed", ended_at=_now(), outcome="start_failed")
            self.store.set(key, json.dumps({"tries": tries + 1}))
            for sub in ("repo", "home"):
                shutil.rmtree(workdir / sub, ignore_errors=True)
            self.notify(f"{m.id}: could not start the conflict resolver: {e}", m.id, kind="error")
            self._park_merge(t, "resolver could not start")
            return "later"
        self.store.update_run(run_id, handle=handle)
        self._unpark_merge(t.id)
        self.board.update(m.id, log=f"resolver: started run {run_id} ({label}) for the merge conflict in "
                                    f"{', '.join(files)}")
        self.store.event("run_started", f"resolver run {run_id} ({label})", m.id)
        self._decide("resolver", "start", f"merge conflict in {', '.join(files)}: try {tries + 1} of {RESOLVER_TRIES} "
                     f"on {label}", m.id, {"run": run_id})
        return "started"

    def _resolver_count(self, tid: str) -> dict:
        """The saved count of a ticket's resolver runs; {} without one or when it is damaged."""
        try:
            data = json.loads(self.store.get(f"resolver_runs:{tid}") or "{}")
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _resolver_runs(self, tid: str) -> dict:
        """Resolver runs of a ticket so far (store `resolver_runs:<id>`, never reset): {"runs": n, "cost": usd}."""
        data = self._resolver_count(tid)
        return {"runs": int(data.get("runs") or 0), "cost": float(data.get("cost") or 0.0)}

    def _count_resolver_run(self, tid: str, runs: int = 1, cost: float = 0.0, started: int | None = None) -> None:
        """`started`: the run this counts, kept in the same write until the next one (`uncount_resolver` reads it)."""
        data = self._resolver_runs(tid) | ({"started": started} if started else {})
        data["runs"] += runs
        data["cost"] = round(data["cost"] + cost, 6)
        self.store.set(f"resolver_runs:{tid}", json.dumps(data))

    def resolver_waits_for(self, run) -> bool:
        """Was the result of this resolver run not acted on yet? Acting on it always replaces the merge state."""
        return json.loads(self.store.get(f"resolver:{run['ticket_id']}") or "{}").get("run") == run["id"]

    def uncount_resolver(self, run) -> None:
        """A resolver run was cut while it started: neither a try nor one of MAX_RESOLVER_RUNS."""
        tid = run["ticket_id"]
        if self.resolver_waits_for(run):
            tries = int(json.loads(self.store.get(f"resolver:{tid}") or "{}").get("tries") or 0)
            self.store.set(f"resolver:{tid}", json.dumps({"tries": tries}))
        if self._resolver_count(tid).get("started") == run["id"]:
            self._count_resolver_run(tid, runs=-1)  # forgets `started`: given back once, and only if it was counted

    def _resolver_budget_spent(self, tid: str) -> bool:
        """MAX_RESOLVER_RUNS reached: the ticket merges without a resolver."""
        return self._resolver_runs(tid)["runs"] >= fixed_values.MAX_RESOLVER_RUNS

    def _resolver_model(self, t: Ticket, tries: int) -> str:
        """Resolver tier: routing (small by default) plus one tier per failed try. A fixed role model wins."""
        if self.cfg.roles["resolver"].model != "auto":
            return self.cfg.models.fixed(self.cfg.roles["resolver"].model, self.cfg.tool)
        return self.cfg.models.model(TIERS[self._tier_index(t, "resolver", extra=tries)], self.cfg.tool)

    def _resolver_tickets(self, m: Ticket, base_ids: list[str]) -> str:
        """ctx/tickets.md for the resolver: goal + acceptance criteria of both sides, nothing else."""
        parts = ["# Tickets on both sides of the conflict\n",
                 f"## Being merged (MERGE_HEAD side): {m.id} · {m.title}\n",
                 conflicts.goal_sections(m.body) or "(no goal written)", ""]
        for bid in base_ids:
            if bid == m.id:
                continue
            try:
                b = self.board.get(bid)
            except (KeyError, BrokenTicketError) as e:
                why = "ticket file is broken" if isinstance(e, BrokenTicketError) else "ticket not on the board"
                parts += [f"## Already on the base branch (HEAD side): {bid}\n", f"({why})", ""]
                continue
            parts += [f"## Already on the base branch (HEAD side): {b.id} · {b.title}\n",
                      conflicts.goal_sections(b.body) or "(no goal written)", ""]
        if not [b for b in base_ids if b != m.id]:
            parts += ["## Already on the base branch (HEAD side)\n",
                      "No ticket found for the base-side commits (a change made outside koi).", ""]
        return "\n".join(parts) + "\n"

    def _resolver_failed(self, t: Ticket, problem: str, retry: bool = True, output: str = "") -> None:
        """Count a failed resolver try (nothing was pushed); retry the merge: next tier, then the builder."""
        key = f"resolver:{t.id}"
        state = json.loads(self.store.get(key) or "{}")
        tries = int(state.get("tries") or 0) + 1
        self.store.set(key, json.dumps({"tries": tries}))
        self.board.update(t.id, log=f"resolver: {problem} (try {tries} of {RESOLVER_TRIES}); nothing was pushed")
        self._conflict_event(t.id, "resolver", list(state.get("files") or []), f"failed: {problem}")
        if output:
            self.store.event("conflict", f"verify output: {output[-500:]}", t.id)
        if not retry:
            return
        try:
            trigger = self.board.get(str(state.get("trigger") or t.id))
        except (KeyError, BrokenTicketError):
            trigger = t
        if trigger.status == "ready_to_merge":
            self.merge(trigger)

    def _check_resolution(self, ws: Path, state: dict) -> str | None:
        """None when the resolver left one merge commit (base, branch) without markers, else the problem."""
        if not (ws / ".git").exists():
            return "the merge workspace is gone"
        files = [str(f) for f in state.get("files") or []]
        if gitmerge.merging(ws):
            if gitmerge.unmerged_files(ws):
                return "conflicts left unresolved: " + ", ".join(gitmerge.unmerged_files(ws))
            gitops.git("add", "-u", cwd=ws)
            gitmerge.conclude_merge(ws)  # resolved and staged but not committed: finish it
        for f in files:
            p = ws / f
            if p.is_file() and conflicts.has_markers(p.read_text(errors="replace")):
                return f"conflict markers left in {f}"
        parents = gitops.git("rev-list", "--parents", "-n", "1", "HEAD", cwd=ws).split()[1:]
        if parents != [state["pre"]["base"], state["theirs"]]:
            return "the merge was not finished as one merge commit of the base and the branch"
        return None

    def _finish_resolver(self, run, t: Ticket, stats: Usage, result: dict, interrupted: bool,
                         timed_out: bool, lost: bool) -> None:
        """A resolver run ended: check it, then save the solved conflict in the ticket's branch and merge it."""
        workdir, ws = Path(run["workdir"]), Path(run["workdir"]) / "repo"
        out = workdir / "out"
        key = f"resolver:{t.id}"
        state = json.loads(self.store.get(key) or "{}")
        hit = limit_hit(stats, out)
        down = not (interrupted or timed_out or lost) and self._once(
            "service", lambda: self._service_outage(run, stats, result, hit))
        if down:  # the resolver never got to work: the run is given back to MAX_RESOLVER_RUNS
            self._once("cost", lambda: self._count_resolver_run(t.id, runs=-1, cost=stats.cost_usd or 0.0))
        if interrupted or hit or down or (lost and not timed_out and not self._lost_too_often(t.id, "resolver")):
            # not the resolver's fault: same tier, retried later
            self.store.set(key, json.dumps({"tries": int(state.get("tries") or 0)}))
            if (why := self._person_stop(t.id)) and not hit:
                self._finish_held_run(run, t, stats, result, why, ended=False)
                return
            self.store.update_run(run["id"], status="interrupted", outcome="limit" if hit else "outage" if down else "stopped")
            self.board.update(t.id, log=f"resolver: run {run['id']} interrupted; the merge is retried later")
            if hit:
                self._pause_on_limit(stats, run["tool"])
            return
        ok = not stats.is_error and result.get("status") == "success"
        if timed_out:
            outcome, reason = "timeout", f"timed out after {self.cfg.limits.run_timeout_min} min"
        elif not result:
            outcome, reason = "no_result", f"no result.json ({stats.subtype or 'no output'})"
        else:
            outcome, reason = str(result.get("status")), str(result.get("summary") or "")
        problem = None if ok else f"run {run['id']} {outcome}: {reason}"
        if ok and state.get("run") != run["id"]:
            problem = "no merge state for this run"
        if ok and not problem:
            try:
                problem = self._check_resolution(ws, state)
            except gitcore.GitError as e:
                problem = f"could not check the resolution: {e}"
        self.store.update_run(run["id"], status="finished" if not problem else "failed",
                              outcome=outcome if ok and not problem else ("bad_resolution" if ok else outcome))
        run_recovery.finished_event(self, run, outcome, stats)
        self._once("cost", lambda: self._count_resolver_run(t.id, runs=0, cost=stats.cost_usd or 0.0))
        self._record_extras(run, t, result)
        members = []
        for mid in state.get("members") or []:
            try:
                members.append(self.board.get(mid))
            except (KeyError, BrokenTicketError):
                pass
        if len(members) != len(state.get("members") or [None]) or any(m.status != "ready_to_merge" for m in members):
            self.store.set(key, None)
            why = self._person_stop(t.id)
            self.board.update(t.id, log=f"resolver: run {run['id']} ended; no merge: {why}" if why else
                              "resolver: the tickets changed while it ran; the merge starts over later")
            return
        if problem:
            self._resolver_failed(t, problem)
            return
        files, base_ids = list(state.get("files") or []), list(state.get("base_ids") or [])
        tries = int(state.get("tries") or 0)
        try:
            extra = conflicts.extra_changes(ws, state["pre"])
            diff = gitops.git("show", "--cc", "--format=", "HEAD", cwd=ws, check=False)[-20000:]
            self._once("resolution", lambda: self._save_resolution(
                t, ws, "resolver", files, base_ids, f"run={run['id']} model={run['model']} cost=${stats.cost_usd:.2f} "
                f"tries={tries + 1} extra={'yes' if extra else 'no'}"))
        except gitcore.GitError as e:
            self.store.set(key, json.dumps({"tries": tries}))
            self.notify(f"{t.id}: could not save the solved conflict, will retry: {e}", t.id, kind="error")
            return
        if extra:
            self._once("extra", lambda: self._note_resolution_extra(
                t.id, {"extra": extra, "diff": diff, "base_ids": base_ids}, gitops.git("rev-parse", "HEAD", cwd=ws)))
        self.store.set(key, json.dumps({"tries": tries, "files": files}))  # last: without `run` it is not processed again
        self.merge(self.board.get(str(state.get("trigger") or t.id)))

    def _note_resolution_extra(self, tid: str, r: dict, sha: str) -> None:
        """The resolver changed lines outside the conflict hunks: tell the human and leave the resolution diff
        as a handoff on the ticket and the base-side tickets (nothing is blocked)."""
        files = ", ".join(r.get("extra") or [])
        text = (f"# {tid} · coordinator\n## Resolution diff\nkoi's conflict resolver changed lines outside the "
                f"conflict hunks while solving the conflict of {tid} ({sha[:12]}): {files}. resolution_extra=True. "
                "Review it; koi merges it when the tests pass.\n\n```diff\n" + str(r.get("diff") or "") + "\n```\n")
        for oid in [tid] + [b for b in r.get("base_ids") or [] if b != tid]:
            try:
                self.board.get(oid)
            except (KeyError, BrokenTicketError):
                continue
            self.board.add_handoff(oid, "coordinator", text.replace(f"# {tid} ·", f"# {oid} ·", 1))
        self.board.update(tid, resolution_extra=True, log=f"resolver changed lines outside the conflict: {files}")
        self.store.event("conflict", f"resolution_extra=True files={files}", tid)
        self.notify(f"{tid}: the conflict resolver changed lines outside the conflict ({files}); "
                    "the resolution diff is in its handoffs for review", tid, kind="conflict")
