"""Scheduling of Supervisor: which agents start this tick across all projects, and the shared usage gate and its pause."""

from __future__ import annotations

import datetime as dt
import traceback
from typing import TYPE_CHECKING

from koi import pause as pause_mod
from koi import pause_check, reserve, shared_budget, unstarted, yours_first

if TYPE_CHECKING:  # type hints only: the mixins never import the hub or the engine
    from koi.engine import Engine


class SchedulingMixin:
    # ------------------------------------------------------------- scheduling
    def schedule(self) -> None:
        self._cands: list[tuple[Engine, object]] = []
        self._reserved: dict[str, list[str]] = {}
        self._gates: dict[str, tuple] = {}  # project -> (gate, its max_parallel, shared by projects), for unstarted.py
        self._yours_ready: list = []  # the budgets on which a ticket of a person can start (`yours_first.py`)
        self._own_waits = False  # tickets koi filed itself wait for usage this round
        try:
            self._schedule()
            self._gate_while_busy()
        finally:
            try:
                unstarted.explain(self)  # after the starts: which limit held the others
            except Exception:
                pass

    def _gate_while_busy(self) -> None:
        """With every slot busy, or only tickets that give way, nothing asks the gate; it still says whether the next
        agent may start."""
        subs = [e for e in self.engines.values() if self.sub_budget is not None and e.budget is self.sub_budget]
        if self.last_gate_info is None and subs and (self._own_waits or reserve.claude_runs(subs)):
            self.last_gate_info = self._gate_info(self.sub_budget.gate(), self._scope_max(subs), self.running_total())

    def _schedule(self) -> None:
        shared_budget.follow(self)  # first: the pause and the reserve below are judged with what counts now
        pause_check.recheck(self)
        reserve.protect(self)
        shared_budget.refresh(self)  # the settings may have changed: who waits on the Claude budget now
        pending: list[tuple[tuple[bool, bool], int, int, tuple[int, int], Engine, object, str]] = []
        reserved: dict[str, list[str]] = {}
        index = {name: i for i, name in enumerate(self.engines)}  # registered order: breaks fairness ties only

        def global_free() -> float:
            total = self.gcfg.max_agents_total
            if total is None:
                return float("inf")
            return total - sum(len(x.store.active_runs()) for x in self.engines.values()) \
                - sum(len(v) for v in reserved.values())

        for e in self.engines.values():  # finish before starting, in every project, before any other start
            e.global_free = global_free
            # one subscription budget limits every project, so its gate counts agents across all of them
            e.running_total = self.running_total if self.sub_budget is not None and getattr(e, "budget", None) is self.sub_budget else None
            try:
                reserved[e.cfg.name] = e.prepare_schedule()
            except Exception:
                reserved[e.cfg.name] = []
                e.notify(f"{e.cfg.name}: scheduling error: {traceback.format_exc(limit=3)}", kind="error")
                if self.strict:
                    raise
        for e in self.engines.values():
            try:
                cands = e.candidates()
            except Exception:
                e.notify(f"{e.cfg.name}: scheduling error: {traceback.format_exc(limit=3)}", kind="error")
                if self.strict:
                    raise
                continue
            self._cands.extend((e, t) for t, _ in cands)
            for k, (t, role) in enumerate(cands):
                # fair: at equal bug flag, priority and place, the project whose last start is longest ago goes first
                fair = self.start_order.key(e.cfg.name, index[e.cfg.name])
                pending.append(((yours_first.waits_last(e, t), t.kind != "bug"), t.priority, k, fair, e, t, role))
        if not pending:
            return
        self._reserved = reserved
        # koi's own tickets last while usage is tight, bugs first, then priority (as Engine.candidates), then fairness
        pending.sort(key=lambda p: p[:4])
        yours_first.note_ready(self, [p[4:] for p in pending])
        go = [p for p in pending if not yours_first.holds(self, *p[4:])]
        self._own_waits, pending = len(go) < len(pending), go
        if not pending:
            return

        active = {name: len(e.store.active_runs()) for name, e in self.engines.items()}
        total = self.gcfg.max_agents_total
        free = float("inf") if total is None else total - sum(active.values())
        free -= sum(len(v) for v in reserved.values())  # a reserved slot goes to no other start
        for name, v in reserved.items():
            active[name] += len(v)
        if free <= 0:
            return

        for p in [p for p in pending if p[4].is_command_role(p[6])]:  # shell commands: no budget gate
            pending.remove(p)
            if free > 0 and active[p[4].cfg.name] < p[4].cfg.billing.max_parallel and p[4].try_start(p[5], p[6]):
                free -= 1
                active[p[4].cfg.name] += 1
                self._note_starts(p[4])
        if not pending:
            return
        for p in [p for p in pending if p[4].is_unmetered_by_claude(p[5], p[6])]:  # codex etc.: own caps, no /usage gate
            pending.remove(p)
            if free > 0 and active[p[4].cfg.name] < p[4].cfg.billing.max_parallel and p[4].try_start_unmetered(p[5], p[6]):
                free -= 1
                active[p[4].cfg.name] += 1
                self._note_starts(p[4])
        if not pending:
            return

        def fallbacks(engines: list[Engine]) -> None:
            """Claude is waiting for these engines: start what may run on the fallback tool."""
            nonlocal free, pending
            for e in self.start_order.sorted_engines(engines, index):  # fair among the waiting projects
                if e in handled:
                    continue
                handled.add(e)
                mine = [(p[5], p[6]) for p in pending if p[4] is e]
                room = min(e.cfg.billing.max_parallel - active[e.cfg.name], free)
                n = e.start_fallbacks(mine, int(room)) if mine and room > 0 else 0
                free -= n
                active[e.cfg.name] += n
                self._note_starts(e, n)
                busy = {r["ticket_id"] for r in e.store.active_runs()}
                pending = [p for p in pending if p[4] is not e or p[5].id not in busy]

        handled: set = set()
        sub_free = None
        sub_engines = [e for e in self.engines.values() if e.budget is self.sub_budget and self.sub_budget]
        if self.sub_budget and any(p[4] in sub_engines for p in pending):
            gate = self.sub_budget.gate()
            shared_max = self._shared_max()
            for e in sub_engines:
                self._gates[e.cfg.name] = (gate, shared_max or e.cfg.billing.max_parallel, True)
            self.last_gate_info = self._gate_info(gate, self._scope_max(sub_engines), self.running_total())
            if gate.allowed == 0:
                fallbacks(sub_engines)
                if not any(e.usage_paused() for e in sub_engines):  # already paused: don't notify every tick
                    self._pause_subscription(sub_engines, gate)
                pending = [p for p in pending if p[4] not in sub_engines]
            else:
                sub_engines[0].note_gate(gate)  # every tick: the usage-read warning counts reads
                self.last_gate = gate.reason
                sub_free = gate.allowed - sum(active[e.cfg.name] for e in sub_engines)

        api_free = {}
        api_info = None
        api_limited = False
        for e in self.engines.values():
            if e not in sub_engines:
                g = e.budget.gate()
                self._gates[e.cfg.name] = (g, e.cfg.billing.max_parallel, False)
                if api_info is None or (not api_limited and g.allowed < e.cfg.billing.max_parallel):
                    api_info = self._gate_info(g, e.cfg.billing.max_parallel, len(e.store.active_runs()))  # first limiting gate wins
                    api_limited = g.allowed < e.cfg.billing.max_parallel
                if g.allowed == 0:
                    paused = e.usage_paused()
                    fallbacks([e])
                    if not paused:
                        e._pause_for(g.reason, g.resume_at, g)
                api_free[e.cfg.name] = min(e.cfg.billing.max_parallel, g.allowed) - active[e.cfg.name]

        sub_info = self.last_gate_info
        sub_limited = sub_info is not None and sub_info["allowed"] < sub_info["max"]
        if api_info is not None and (sub_info is None or (api_limited and not sub_limited)):
            self.last_gate_info = api_info  # report the gate that actually limits koi
        fallbacks([e for e in self.engines.values() if e.usage_paused()])
        # a paused engine's candidates are fallback-only: never start them on the primary tool
        pending = [p for p in pending if p[4].is_command_role(p[6]) or not p[4].usage_paused()]

        for _, _, _, _, e, t, role in pending:
            if free <= 0:
                break
            name = e.cfg.name
            if e in sub_engines:
                if sub_free is None or sub_free <= 0 or active[name] >= e.cfg.billing.max_parallel:
                    continue
            elif api_free.get(name, 0) <= 0:
                continue
            if e.try_start(t, role):
                free -= 1
                active[name] += 1
                self._note_starts(e)
                if e in sub_engines:
                    sub_free -= 1
                else:
                    api_free[name] -= 1

    def _pause_subscription(self, engines: list[Engine], gate) -> None:
        resume = gate.resume_at or dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)
        for i, e in enumerate(engines):
            if i == 0:
                e._pause_for(gate.reason, resume, gate, pause_mod.claude_pause_tool(e.cfg))  # one notification for the account
            else:
                e._set_pause(resume, gate, pause_mod.claude_pause_tool(e.cfg))
