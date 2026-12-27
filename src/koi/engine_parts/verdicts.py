"""Verdicts of Engine: pass, reject, judge, bounce, conflict, fail, replan, needs human."""

from __future__ import annotations

from typing import Any
from koi import needs, push_text
from koi.board import Ticket
from koi.config import TIERS
from koi.workflow import END, NEEDS_HUMAN
from koi.engine_parts.common import BUILD_ROLES, build_role, MAX_INFRA_FAILURES, PLAN_ROLES


class VerdictsMixin:
    def _decay_floor(self, t: Ticket, role: str) -> None:
        """A run of `role` succeeded: its kept floor steps one tier down (never stays on inertia, T-290)."""
        kept = self._floor(t, role)
        if kept is None:
            return
        floors = {k: v for k, v in dict(t.meta.get("min_tiers") or {}).items() if k != role}
        self._drop_floor_why(t, role)
        if kept - 1 > self._tier_index(t, role, failures=False, floor=False):
            floors[role] = TIERS[kept - 1]
        self.board.update(t.id, min_tiers=floors, min_tier="")

    def _drop_floor_why(self, t: Ticket, role: str) -> None:
        fw = t.meta.get("floor_why")
        if isinstance(fw, dict) and role in fw:
            self.board.update(t.id, floor_why={k: v for k, v in fw.items() if k != role})

    def _pass(self, t: Ticket, role: str, log: str, to_label: str = "", target: str | None = None) -> None:
        """Move a ticket to its stage's `on_pass`. The end stage (with a branch) goes through the merge flow."""
        self._once("floor", lambda: self._decay_floor(t, role))
        t = self.board.get(t.id)
        stage = self._stage(t, role)
        target = target or stage.on_pass
        extra: dict[str, Any] = {}
        if t.meta.get("loops"):
            extra["loops"] = {k: v for k, v in dict(t.meta["loops"]).items() if k != stage.id}
        if target == END and not t.meta.get("branch"):
            self.board.update(t.id, status=END, attempts=0, log=f"{log}, done", **extra)
            return
        ship = target == END or target == "ready_to_merge"
        target = "ready_to_merge" if ship else target
        self.board.update(t.id, status=target, attempts=0, log=f"{log}, {to_label}" if to_label and not ship else log, **extra)
        if not ship:
            return
        _, waiting = self.ship_state(self.board.get(t.id))
        if waiting:  # merged (or published) together when the last partner passes
            self.notify(f"{t.id} “{t.title}” passed and waits for {', '.join(waiting)}: they ship together",
                        t.id, kind="waiting", push=False)
            return
        if self.cfg.git.auto_merge:
            self.merge(self.board.get(t.id))
        else:
            self.publish(self.board.get(t.id))

    def _count_to_limit(self, t: Ticket, log: str, **count: Any) -> Ticket:
        """Write a count that reached its limit. A later write moves the ticket, so the run being finished notes the new
        count as its own: after a kill in between koi goes on from there (T-517)."""
        def write() -> None:
            self.board.update(t.id, log=log, **count)
            if self._finishing:
                self._finishing.expect(count)
        self._once(f"limit {t.id}", write)
        return self.board.get(t.id)

    def _reject(self, t: Ticket, role: str, why: str, kind: str = "code", by_run: bool = True) -> None:
        """A stage failed its check: follow `on_fail`. `by_run=False`: koi itself found it, not the last run of `role`. Back to a coding stage is a bounce (limit: limits.max_bounces,
        then re-plan); any other loop counts against the stage's `max_loops` (then needs_human)."""
        stage = self._stage(t, role)
        target = stage.on_fail
        if target == NEEDS_HUMAN:
            self._needs_human(t, why)
            return
        tstage = self.cfg.workflow.get(target)
        if tstage is not None and tstage.writes_code:
            self._bounce(t, why, kind=kind, target=target, by=role if by_run else None)
            return
        loops = dict(t.meta.get("loops") or {})
        n = self._once(f"count {t.id}", lambda: int(loops.get(stage.id) or 0) + 1)
        loops[stage.id] = n
        if stage.max_loops and n > stage.max_loops:
            self._needs_human(self._count_to_limit(t, f"{why} ({n}x)", loops=loops), f"{why}; looped {stage.max_loops}x through {stage.id}")
            return
        self.board.update(t.id, status=target, loops=loops, attempts=0, log=f"{why}, back to {target} ({n}/{stage.max_loops or 'unlimited'})")

    def _judge(self, tid: str, role: str | tuple[str, ...], q: int) -> None:
        """Record whether the latest run of `role` on a ticket was good (1) or bad (0). Never raises."""
        try:
            run = self.store.last_run(tid, role)
            if run is not None and run["status"] != "interrupted" and not str(run["outcome"] or "").startswith("max_turns"):
                self.store.set_quality(run["id"], q)
        except Exception as e:
            self.store.event("learning_error", f"could not record run quality: {e}", tid)

    def _judge_merged(self, tid: str) -> None:
        try:
            self.store.mark_good(tid)
        except Exception as e:
            self.store.event("learning_error", f"could not record run quality: {e}", tid)

    def _bounce(self, t: Ticket, why: str, kind: str = "code", target: str = "in_progress",
                by: str | None = None) -> None:
        """`by`: the role whose run rejected the work; it is recorded so an escalation can name it."""
        self._judge(t.id, BUILD_ROLES, 0)
        bounces = self._once(f"count {t.id}", lambda: int(t.meta.get("bounces") or 0) + 1)
        extra: dict = {}
        if kind == "docs":  # still a bounce, but it does not escalate the tier past medium
            extra["docs_bounces"] = int(t.meta.get("docs_bounces") or 0) + 1
            why = f"{why} (docs only)"
        if bounces >= self.cfg.limits.max_bounces:
            self._replan(self._count_to_limit(t, f"{why} ({bounces}x)", bounces=bounces, **extra), f"{why}, {bounces} times in a row",
                         floor_role=build_role(t, self.cfg.workflow))
        else:
            self.board.update(t.id, status=target, bounces=bounces, attempts=0, **extra, log=f"{why}, back to the {build_role(t, self.cfg.workflow)}")
            self._decide("retry", f"bounce {bounces}", why, t.id, {"kind": kind, "why": why, **self._run_data(t.id, by)})

    def _run_data(self, tid: str, role: str | None) -> dict:
        run = self.store.last_run(tid, role) if role else None
        return {"by": role, "run": run["id"], "model": run["model"]} if run is not None else {}

    def _conflict(self, t: Ticket, why: str, base_sha: str | None = None) -> None:
        """A merge conflict is not the programmer's fault: count it apart from bounces.

        With `base_sha`: if the base moved since the last counted conflict, the earlier rebase worked and the base
        simply raced ahead again. That is not counted (hard cap: 3x the retry limit, then needs_human)."""
        limit = self.cfg.limits.max_conflict_retries
        if base_sha:
            key = f"conflict_base:{t.id}"
            last = self.store.get(key)
            self.store.set(key, base_sha)
            role = build_role(t, self.cfg.workflow)
            if last and last != base_sha:
                rkey = f"conflict_races:{t.id}"
                races = int(self.store.get(rkey) or 0) + 1
                self.store.set(rkey, str(races))
                if races >= 3 * limit:
                    self.board.update(t.id, log=f"{why} (base moved {races}x)")
                    self._needs_human(self.board.get(t.id), f"{why}, the base branch moved {races} times in a row")
                else:
                    self.board.update(t.id, status="in_progress", attempts=0,
                                      log=f"{why}; base moved since the last rebase, not counted, back to the {role} to rebase")
                return
        n = int(self.board.get(t.id).meta.get("conflicts") or 0) + 1
        if n >= limit:
            self.board.update(t.id, conflicts=n, log=f"{why} ({n}x)")
            self._needs_human(self.board.get(t.id), f"{why}, {n} times in a row")
        else:
            self.board.update(t.id, status="in_progress", conflicts=n, attempts=0,
                              log=f"{why}, back to the {build_role(t, self.cfg.workflow)} to rebase")

    def _infra_fail(self, t: Ticket, role: str, reason: str) -> None:
        """The agent never ran properly (Docker, start error, machine): no attempt, no judging, no escalation, no replan."""
        t = self.board.get(t.id)
        n = int(t.meta.get("infra_failures") or 0) + 1
        self.board.update(t.id, infra_failures=n, last_failure=f"infra: {reason}"[:200],
                          log=f"{role} could not run ({reason}); not counted as a failure ({n}/{MAX_INFRA_FAILURES})")
        self._decide("retry", "infra", f"{role} could not run ({reason}); not counted as a failure, model unchanged",
                     t.id, {"role": role, "infra_failures": n})
        if n >= MAX_INFRA_FAILURES:
            self._needs_human(self.board.get(t.id), f"could not start {n} times in a row (infrastructure, not the model): "
                              f"{reason}", return_to=t.status)

    def _fail(self, t: Ticket, role: str, reason: str) -> None:
        self._judge(t.id, role, 0)
        t = self.board.get(t.id)
        attempts = self._once(f"count {t.id}", lambda: int(t.meta.get("attempts") or 0) + 1)
        self.board.update(t.id, last_failure=str(reason)[:200])
        if attempts >= self.cfg.limits.max_attempts:
            t = self._count_to_limit(t, f"{role} failed: {reason}", attempts=attempts)
            if role in PLAN_ROLES:  # nobody plans for them
                self._needs_human(t, f"{role} failed {attempts} times; last: {reason}")
            else:
                self._replan(t, f"{role} failed {attempts} times; last: {reason}")
        else:
            self.board.update(t.id, attempts=attempts, log=f"{role} failed ({reason}); retrying")
            t = self.board.get(t.id)
            nxt, _, up = self._model_plan(t, role, self._tool(self._stage(t, role)))
            self._decide("retry", f"attempt {attempts + 1}", f"{role} failed: {reason}"
                         + (f" -> escalated to {nxt}" if up else ""), t.id, {"role": role, "run": self._run_data(t.id, role).get("run")})

    @staticmethod
    def _quality_failure(why: str) -> bool:
        """Was a failure about the model's work (rejections, failed checks) and not about turns, time, usage, conflicts or docs?"""
        w = why.lower()
        return not any(x in w for x in ("out of turns", "timed out", "timeout", "stall", "usage", "rate limit",
                                        "conflict", "docs only", "no branch", "without any commits",
                                        "could not start:", "machine or container stopped"))

    def _replan(self, t: Ticket, why: str, floor_role: str | None = None, judge: bool = True) -> None:
        """Send a stuck ticket back to the planner (who decides as product owner) before involving a human.
        `judge=False`: the last run did nothing wrong, so it does not count against its model."""
        ideas = self.cfg.workflow.get("backlog")
        builds = ideas is not None and ideas.roles[:1] == ["builder"]
        who = "builder" if builds else "planner"
        if judge:
            self._judge(t.id, who, 0)
        replans = int(t.meta.get("replans") or 0)
        if replans >= self.cfg.limits.max_replans:
            self._needs_human(t, f"{why} (already re-planned {replans}x)", return_to=t.status)
            return
        advice = ("Write a corrected, more concrete plan, then build it." if builds
                  else "Write a corrected, more concrete plan. Split the ticket if it is too big.")
        self.board.add_handoff(t.id, "coordinator", (
            f"# {t.id} · coordinator\n## Why this ticket is back with the {who}\n{why}\n\n"
            f"## What the {who} should do\n- Read every handoff, including reviewer and tester reports.\n"
            "- Answer any open questions yourself as the product owner. Choose the simplest reasonable option and "
            "write the decision down. Ask a human only for money, security, legal, privacy or irreversible or "
            "public actions (then set \"human_only\": true in result.json).\n"
            f"- {advice} Work already on the "
            "branch is kept; say what to keep or undo.\n"))
        role = floor_role or (t.role if t.role in self.cfg.roles else "programmer")
        floors: dict = {}  # normal routing again, unless the failure was about model quality: then floor that role only
        fwhy = dict(t.meta.get("floor_why") or {}) if isinstance(t.meta.get("floor_why"), dict) else {}
        stall = "without progress" in why.lower()
        if role != "planner" and (self._quality_failure(why) or stall):
            floors = {k: v for k, v in dict(t.meta.get("min_tiers") or {}).items() if k != role}
            floors[role] = TIERS[self._tier_index(t, role)]
            if stall:
                fwhy[role] = "out of turns without progress"
            else:
                fwhy.pop(role, None)
        else:
            fwhy.pop(role, None)
        self.board.update(t.id, status="backlog", attempts=0, bounces=0, docs_bounces=0, conflicts=0, continuations=0, stalled=0,
                          replans=replans + 1, infra_failures=0,
                          min_tiers=floors, min_tier="", floor_why=fwhy,
                          log=f"back to the {who}: {why}")
        self.store.event("replan", why, t.id)
        self._decide("retry", "replan", why, t.id, {"replans": replans + 1})

    def _held_text(self, t: Ticket, why: str, command: str) -> str:
        """The short push of a held ticket: its question, its failed attempts, or the reason."""
        todo = needs.chat_command(t.id, command) or command
        if question := needs.question_text(why):
            return push_text.asks(t.id, question, todo)
        attempts = int(t.meta.get("attempts") or 0)
        if needs.gave_up(t, why, self.cfg.limits.max_attempts):
            return push_text.failed(t.id, attempts, str(t.meta.get("last_failure") or ""), todo)
        return push_text.held(t.id, why, todo)

    def _needs_human(self, t: Ticket, why: str, return_to: str | None = None, push: bool = True,
                     how: str | None = None) -> None:
        """`how`: what the notification says to do, when the command of `koi todo` (`needs.hold_command`) is not enough."""
        if return_to in (None, t.status):
            return_to = t.origin  # started from Ideas: back to Ideas, where it may still be split
        self.board.update(t.id, status="needs_human", return_to=return_to, log=f"needs human: {why}")
        command = needs.hold_command(self.board.get(t.id), why, self.cfg, self.store)
        how = how or command
        self.notify(f"{t.id} “{t.title}” needs you: {why}\n→ {how} | koi show {t.id}", t.id,
                    kind="needs_human", push=push, short=self._held_text(t, why, command))
        self._decide("needs_human", "human", why, t.id, {"return_to": return_to})
