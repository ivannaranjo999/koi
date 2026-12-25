"""Scheduler of Engine: candidates, starting runs, fallbacks, schedule preparation."""

from __future__ import annotations

import datetime as dt
import random
from typing import Any

from koi import dropped, gates, limit_reasons, ticket_ids, times
from koi import budget as budget_mod, executors, fallback, jobs, ops, routines, runner_health, same_files
from koi import pause as pause_mod
from koi import queue as queue_mod
from koi.board import CLOSED, BrokenTicketError, Ticket
from koi.workflow import END, NEEDS_HUMAN
from koi.engine_parts.common import BUILD_ROLES, touches_overlap


class ScheduleMixin:
    def image_rebuild_holds(self, role: str, now=None, image_state=None) -> bool:
        """True when `role` must wait: it needs the image, which is stale or lacks its browser label, and its rebuild job is due."""
        if role not in self.IMAGE_ROLES or self.cfg.runner.kind != "docker":
            return False
        job = jobs.REGISTRY.get("image_rebuild")
        if job is None or not jobs.enabled(self, job):
            return False
        from koi import lifecycle
        st = (image_state or lifecycle.image_state)(self.cfg.runner.image)
        if not (st.get("exists") and (st.get("stale") or st.get("label_missing"))):
            return False
        nxt = jobs.next_run(job, jobs.load_state(self, job.name), now or jobs.utcnow())
        return nxt is None or (now or jobs.utcnow()) >= nxt or bool(jobs.load_state(self, job.name).get("running"))

    def _usage_gate_text(self) -> str:
        """`Paused: week usage ahead of pace. Resuming Sun 14:55.` for the queue (one source: `pause.pause_text`)."""
        return pause_mod.pause_text(pause_mod.pause_state(self.store), raw=True) or "Paused for usage."

    def _usage_gate_when(self) -> str:
        p = pause_mod.pause_state(self.store)
        when = times.token(p.get("until")) if p else ""
        return f"at {when}" if when else ""

    def candidates(self) -> list[tuple[Ticket, str]]:
        """Tickets that could start a run now, in order, respecting per-role limits and ticket budgets.

        Finish before starting (T-300): conflict resolvers for parked merges are not candidates; `schedule()`
        starts them first and reserves their slot. More than limits.max_merging tickets in Merging hold new builds."""
        self.file_capped = 0  # T-299: tickets held this tick by limits.max_same_file (the speed sentence's cause)
        self._check_holds()  # first: full checks also run while koi is paused, so a pause is not what they wait for
        if self.store.get("paused") == "1":
            self._hold("paused", pause_mod.pause_text(pause_mod.pause_state(self.store), raw=True),
                       clears_when="until you resume (koi resume)")
            return []
        if self._runner_gate_closed():  # Docker itself is broken: no run of any kind can start
            self._hold("docker_gate", "Docker is not working: no run can start",
                       clears_when="when Docker answers again")
            return []
        only_commands = self.usage_paused()  # waiting for tokens: only shell-command stages may start
        if only_commands:  # T-365: one global reason (what paused koi, the numbers, when it ends) for status and queue
            self._hold("usage_gate", self._usage_gate_text(), clears_when=self._usage_gate_when())
        tickets = self.board.tickets()
        active = self.store.active_runs()
        busy = {r["ticket_id"] for r in active}
        per_role: dict[str, int] = {}
        for r in active:
            per_role[r["role"]] = per_role.get(r["role"], 0) + 1
        _, waiting = ops.plan_queue(tickets, busy, self.cfg.limits.plan_ahead, self.cfg.workflow,
                                    same_files.planning_credit(self.cfg, tickets))
        waiting_ids = {t.id for t in waiting}
        # tickets that hold their files; a fresh ticket waits when max_same_file of them share a file with it
        cap = max(1, int(self.cfg.limits.max_same_file))
        holders = same_files.holders(self.cfg, tickets)
        files_of: dict[str, list[str]] = {}  # effective touches, read once per tick (each may ask git)

        def files(t: Ticket) -> list[str]:
            if t.id not in files_of:
                files_of[t.id] = same_files.effective_touches(self.cfg.repo, t)
            return files_of[t.id]

        def is_fresh(t: Ticket) -> bool:
            return self.role_for(t) in BUILD_ROLES and not t.meta.get("branch") and bool(t.touches)

        def overlaps(t: Ticket) -> bool:
            return is_fresh(t) and any(hid != t.id and touches_overlap(files(t), ht) for hid, ht in holders)

        pairs = self._pingpong_pairs()

        def pp_hold(t: Ticket) -> str:
            """The pair (as 'A+B') whose files this new, `touches`-declaring ticket overlaps, else ''."""
            if not pairs or not t.touches or t.meta.get("branch"):
                return ""
            for a, b, fl in pairs:
                if t.id not in (a, b) and touches_overlap(files(t), fl):
                    return f"{a}+{b}"
            return ""

        merging = sum(1 for x in tickets if x.status == "ready_to_merge")
        wip_full = merging > max(0, int(getattr(self.cfg.limits, "max_merging", 2)))
        out = []
        # `touches` is a preference (non-overlapping first within a priority) plus a cap per file
        remaining = []
        status_of = {x.id: x.status for x in tickets}
        for t in tickets:
            if t.id in busy:
                continue
            if self.store.get(f"check:{t.id}"):
                continue  # explained by _check_holds
            elif self.ready(t, tickets):
                remaining.append(t)
            elif t.status in self.active:
                open_deps = [d for d in t.depends_on if status_of.get(d) != "done"]
                gone = dropped.blockers(t, status_of)  # it would wait forever: Needs you has it too
                self._hold("depends_on", dropped.depends_text(gone) if gone else "waits for " + ", ".join(open_deps), t.id,
                           clears_when="when you decide (koi todo)" if gone else "when " + ", ".join(open_deps) + " is done",
                           data={"deps": open_deps})
            elif t.status in self.approve_stages:
                self._hold("approval", gates.describe(t), t.id, clears_when="when you say OK or answer", stage=t.status)
            elif t.status not in (*CLOSED, "split", "ready_to_merge", END):
                self._hold(f"status:{t.status}", f"is {t.status.replace('_', ' ')}: koi does not start it", t.id,
                           clears_when="when a person moves it on" if t.status == NEEDS_HUMAN else "")
        self.ranked = []
        while remaining:
            # order: bug fixes first, then priority (1 before 5), then closer to done (later workflow
            # stage), then fewer overlapping files (touches), then ticket number (T-232)
            keys = {x.id: {"bug": x.kind == "bug", "priority": x.priority,
                           "depth": self.cfg.workflow.depth(x.status), "overlap": overlaps(x),
                           "number": x.number} for x in remaining}
            t = min(remaining, key=lambda x: queue_mod.sort_tuple(keys[x.id]))
            remaining.remove(t)
            role = self.role_for(t)
            self.ranked.append({"id": t.id, "rank": len(self.ranked) + 1, "key": keys[t.id], "role": role})
            if role is None:
                self._hold("no_role", "no agent is set for this stage", t.id)
                continue
            fresh = is_fresh(t)
            # before the role limit: the file is what the ticket still waits for when a slot is free again
            if fresh and (blocked := same_files.blockers(t.id, files(t), holders, cap, tickets)):
                why = same_files.wait_text(blocked, cap)
                self._hold("same_files", why, t.id, clears_when=same_files.clears_when(blocked, cap),
                           data={"holders": same_files.holder_ids(blocked), "cap": cap, "files": list(blocked)})
                self.file_capped += 1
                self._decide("start", "wait", f"{role} waits (max_same_file={cap}): {why}", t.id, once=True)
                continue
            if per_role.get(role, 0) >= self._role_cfg(role).max_parallel:
                self._hold("role_limit", tid=t.id, **limit_reasons.reason(
                    "role_limit", per_role.get(role, 0), self._role_cfg(role).max_parallel, role))
                continue
            if only_commands and not self.is_command_role(role) and not self.fallback_tool(t, role) \
                    and not self.is_unmetered_by_claude(t, role):
                self._hold("usage_gate", self._usage_gate_text() + " Only shell-command stages run.", t.id,
                           clears_when=self._usage_gate_when())
                continue
            if self._waits_for_service(t, self._next_tool(t, role, only_commands)):
                continue
            if wip_full and role in BUILD_ROLES:
                self._hold("wip_full", tid=t.id, stage=self._first_coding_status(),
                           **limit_reasons.reason("wip_full", merging, self.cfg.limits.max_merging))
                self._decide("start", "wait", f"build waits: {merging} tickets wait in Merging "
                             f"(limits.max_merging={self.cfg.limits.max_merging})", t.id, once=True)
                continue
            if self.image_rebuild_holds(role):
                self._hold("image_rebuild", f"{role} waits: the agent image is stale and is being rebuilt", t.id,
                           clears_when="when the image rebuild ends")
                self._decide("start", "wait", f"{role} waits: the agent image is stale and is being rebuilt",
                             t.id, once=True)
                if routines.load_state(self, "image_rebuild_after_release").get("last_result") != f"{role} held":
                    routines.report(self, "image_rebuild_after_release", True, f"{role} held")
                continue
            if held_by := pp_hold(t):
                self._hold("pingpong", f"its files overlap the conflicting pair {held_by}", t.id,
                           clears_when="when both landed", data={"pair": held_by})
                self._decide("start", "wait", f"{role} waits: its files overlap the ping-pong pair {held_by} "
                             "(they conflicted twice); it starts when both landed", t.id, once=True)
                continue
            if t.id in waiting_ids:  # just-in-time planning: enough tickets are planned ahead already
                self._hold("plan_ahead", f"enough tickets are planned ahead, limit {self.cfg.limits.plan_ahead} (limits.plan_ahead)",
                           t.id, clears_when="when a planned ticket starts building")
                continue
            if self.budget.ticket_over_budget(t.id):
                self._hold("ticket_budget", "the ticket budget is used up", t.id)
                self._needs_human(t, f"ticket budget of ${self.cfg.billing.per_ticket_usd:.2f} used up")
                continue
            if fresh:
                holders.append((t.id, files(t)))
            per_role[role] = per_role.get(role, 0) + 1
            out.append((t, role))
        return out

    def is_unmetered_by_claude(self, t: Ticket, role: str) -> bool:
        """True when this ticket's next run uses an AI tool that is not claude, however it is billed: it never waits
        for the Claude `/usage` gate, only for its own caps (`budget.tool_gate`)."""
        if self.is_command_role(role):
            return False
        try:
            return self._tool_unmetered(self._tool(self._stage(t, role)))
        except executors.UnknownExecutorError:
            return False

    @staticmethod
    def _tool_unmetered(tool: str) -> bool:
        """An AI tool that is not claude (its billing does not matter)."""
        return tool not in (executors.DEFAULT, "command")

    def _tool_open(self, t: Ticket, tool: str) -> bool:
        """The tool's own caps (budget.tool_gate) and its AI service allow another run; otherwise holds the ticket and says why once."""
        if self._waits_for_service(t, tool):
            return False
        g = budget_mod.tool_gate(self.cfg, self.store, tool)
        if g.allowed == 0:
            if g.reason != self._tool_gate_reason.get(tool):
                self._tool_gate_reason[tool] = g.reason
                self.store.event("budget", g.reason)
            self._hold("tool_gate", g.reason or f"the {tool} budget is used up", t.id,
                       clears_when=f"at {times.token(g.resume_at)}" if g.resume_at else "")
            return False
        self._tool_gate_reason.pop(tool, None)
        return True

    def try_start_unmetered(self, t: Ticket, role: str) -> bool:
        """Start a run on a tool other than claude if its own caps (budget.tool_gate) allow it."""
        return self._tool_open(t, self._tool(self._stage(t, role))) and self.try_start(t, role)

    @staticmethod
    def is_command_role(role: str) -> bool:
        """The role `role_for` gives a ticket in a `tool: command` stage (it has no prompt and no cost)."""
        return role == "command"

    def fallback_tool(self, t: Ticket, role: str) -> str | None:
        """The fallback tool this ticket's next stage may run on while the usage gate is closed, or None."""
        try:
            if self._fallback_failed(t, role):
                return None
            stage = self._stage(t)
            return fallback.choose(self.cfg, stage, t.meta, stage.tool or self.cfg.tool, gate_closed=True)
        except Exception:
            return None

    def _fallback_failed(self, t: Ticket, role: str) -> bool:
        """The ticket's last run of `role` was a fallback that failed: the retry waits for the primary tool.
        A broken machine (`infra`, `host_restart`) says nothing about the tool."""
        last = next((r for r in self.store.runs(t.id) if r["role"] == role and r["status"] != "running"), None)
        return bool(last and last["fallback"] and last["status"] == "failed"
                    and last["outcome"] not in ("infra", "host_restart"))

    def start_fallbacks(self, cands: list[tuple[Ticket, str]], slots: int) -> int:
        """Start the candidates that may run on the fallback tool (gate closed). Returns how many started."""
        n = 0
        for t, role in cands:
            if n >= slots:
                break
            tool = None if self.is_command_role(role) else self.fallback_tool(t, role)
            if tool and self._tool_open(t, tool) and self.try_start(t, role, tool_override=tool):
                n += 1
                routines.report(self, "fallback_tool", True, f"{t.id} {role} started on {tool}")
        return n

    def try_start(self, t: Ticket, role: str, tool_override: str | None = None) -> bool:
        if not self.mcp_ready(t, role):
            return False
        try:
            self.start_run(t, role, tool_override)
            self.started_tick.append(t.id)
            return True
        except (executors.UnknownExecutorError, executors.McpUnsupportedError) as e:  # a tool this koi cannot run: a human picks another one
            self.notify(f"{t.id}: could not start {role}: {e}", t.id, kind="error")
            self._needs_human(t, str(e))
            return False
        except runner_health.InfraError as e:  # Docker is broken, not the ticket: no attempt, no escalation
            self._runner_infra(e.problem, t.id)
            return False
        except Exception as e:
            self.notify(f"{t.id}: could not start {role}: {e}", t.id, kind="error")
            self._infra_fail(t, role, f"could not start: {e}")
            return False

    # ------------------------------------------------------------ docker gate (T-321)

    def _solo_supervisor(self):
        """The one-project `koi up` supervisor around this engine (lazy: supervisor imports engine)."""
        if self._solo_sup is None:
            from koi.supervisor import Supervisor
            self._solo_sup = Supervisor.solo(self)
        return self._solo_sup

    def schedule(self) -> None:
        """One-project case of `Supervisor.schedule` (the only scheduler); used by tests and helpers."""
        self._solo_supervisor().schedule()

    def prepare_schedule(self) -> list[str]:
        """Steps before any start, run by Supervisor.schedule (T-323): close split
        parents, settle brain notes, finish-first. Returns the ids whose slot stays reserved for the resolver."""
        self.reasons.clear()
        self.ranked = []  # paused ticks return before candidates() sets it (no stale rank)
        self.started_tick = []
        self._close_split_parents()
        self.settle_dropped()
        self._settle_brain_pending()
        return self._finish_first()

    def _finish_first(self) -> list[str]:
        """Finish before starting (T-300): retry merges parked for the conflict resolver (oldest first) before
        any new start, then return the parked ids whose next free slot stays reserved for the resolver."""
        preparing = {tid for tid, c in self._merges.items() if c["kind"] == "rules"}  # it may need the resolver next
        if not (self._parked_merge or preparing) or not (
                self.cfg.git.auto_merge and self.cfg.limits.conflict_resolver):
            return []
        waiting = []
        for tid in sorted(set(self._parked_merge) | preparing, key=ticket_ids.sort_key):
            try:
                t = self.board.get(tid)
                if t.status != "ready_to_merge" or not t.meta.get("branch"):
                    self._unpark_merge(tid)
                    continue
                if self._resolver_blocker() is None and self.store.get("paused") != "1":
                    others = [c for c, _ in self.candidates() if c.id != tid]
                    self.merge(t)
                    if tid not in self._parked_merge and tid not in self._merges and others:
                        self._decide("resolver", "start", f"resolver for {tid} starts before {others[0].id} "
                                     "(finish before starting)", tid)
                testing = self._merges.get(tid, {}).get("kind") == "merge"
                if (self.board.get(tid).status == "ready_to_merge" and not testing
                        and (tid in self._parked_merge or tid in self._merges)):
                    waiting.append(tid)
            except (KeyError, BrokenTicketError):
                continue
        room = self.cfg.roles["resolver"].max_parallel - sum(
            r["role"] == "resolver" for r in self.store.active_runs())
        waiting = [] if self._service_until(self.cfg.tool) else waiting[:max(0, room)]  # an outage: others use the slot
        if waiting:
            self.store.set("resolver_reserved", ",".join(waiting))
        elif self.store.get("resolver_reserved"):
            self.store.set("resolver_reserved", None)
        return waiting

    def _close_split_parents(self) -> None:
        """A split parent becomes done once every child is done or dropped, dropped when all were dropped (once: it leaves
        `split`)."""
        tickets = self.board.tickets()
        for t in tickets:
            if t.status != "split":
                continue
            kids = [c for c in tickets if str(c.meta.get("parent") or "") == t.id]
            # A split parent with no children at all has nothing to wait for, so it closes too.
            if any(c.status not in CLOSED for c in kids):
                continue
            if kids and all(c.status == dropped.DROPPED for c in kids):
                # not ops.set_status: koi closes it, so it must not look like a person's change (`human_status`)
                t = self.board.update(t.id, status=dropped.DROPPED, log=dropped.ALL_PARTS,
                                      **{dropped.REASON: dropped.ALL_PARTS})
                ops.settle_brain(self.cfg, self.store, t)
                continue
            why = self._blocking_why(t.id)
            self.board.update(t.id, status="done", log=f"all {len(kids)} parts done: {t.id} is done")
            if why:
                self._needs_human(self.board.get(t.id), why, return_to="done")
            else:  # held back (needs_human): its folder is settled once a human sets it done
                ops.settle_brain(self.cfg, self.store, self.board.get(t.id))

    def _settle_brain_pending(self) -> None:
        """Settle brain notes still pending for done or dropped tickets (older runs, `koi edit --status done`, drops)."""
        if not self.cfg.brain.enabled:
            return
        for t in ops.settled_pending(self.cfg, self.board):
            ops.settle_brain(self.cfg, self.store, t)

    def ready(self, t: Ticket, tickets: list[Ticket]) -> bool:
        if t.status not in self.active:
            return False
        status = {x.id: x.status for x in tickets}
        return all(status.get(dep) == "done" for dep in t.depends_on)

    def _start_reason(self, t: Ticket, role: str) -> str:
        why = []
        if t.kind == "bug":
            why.append("bug fixes go first")
        depth = self.cfg.workflow.depth(t.status)
        if depth > 0:
            why.append(f"already at {t.status}, closer to done")
        why.append(f"priority {t.priority}")
        if t.touches:
            why.append(f"touches {len(t.touches)} path(s), under the same-file cap of {self.cfg.limits.max_same_file}")
        return f"{role} starts: " + ", ".join(why)
