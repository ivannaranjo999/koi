"""Runner gate and pauses of Engine: infra failures, gate ticks, pause state."""

from __future__ import annotations

import datetime as dt
import json

from koi import times
from koi import executors, outage, pause_check, quiet_events, runner_health, speed, tool_hold
from koi import pause as pause_mod
from koi.engine_parts.common import USAGE_WARN_AFTER


class GateMixin:
    def _runner_gate_closed(self) -> bool:
        return self.cfg.runner.kind == "docker" and bool(runner_health.load_gate().get("closed"))

    def _infra_command(self, code: int, output: str, tid: str | None = None) -> bool:
        """A test command's result that is Docker's failure, not the ticket's (exit 125 + daemon error): close the
        gate and return True; the caller keeps the ticket where it is and retries once the gate opens."""
        if self.cfg.runner.kind != "docker":
            return False
        problem = runner_health.infra_result(code, output)
        if problem is None:
            return False
        self._runner_infra(problem, tid)
        return True

    def _runner_infra(self, problem, tid: str | None = None) -> None:
        """A run could not start because Docker is broken: close the machine-wide gate; the first to see it
        notifies (once), the others only log."""
        now = dt.datetime.now(dt.timezone.utc)
        hint = runner_health.hint_for(problem)
        if runner_health.close_gate(problem, now):
            self.notify(f"Docker cannot start containers: {problem.reason}. Likely fix: {hint}. koi stopped "
                        "starting runs and retries by itself.", tid, kind="infra")
            self.store.event("runner_gate", f"closed: {problem.kind}: {problem.reason}", tid)
            self._decide("start", "wait", f"Docker cannot start containers: {problem.reason}", tid)
            try:
                n = len(runner_health.cleanup_failed())
                self.store.event("runner_gate", f"removed {n} failed container(s)", tid)
            except Exception as e:  # noqa: BLE001
                self.store.event("runner_gate", f"cleanup failed: {e}", tid)
        else:
            self.store.event("runner_gate", f"still closed: {problem.kind}", tid)

    def runner_gate_tick(self) -> None:
        """While the gate is closed and a probe is due, probe Docker; reopen when it works. Never raises."""
        try:
            if not self._runner_gate_closed():
                return
            now = dt.datetime.now(dt.timezone.utc)
            state = runner_health.load_gate()
            if not runner_health.probe_due(state, now):
                return
            ok, detail = runner_health.probe(self.cfg.runner.image, timeout=30)
            if ok:
                if runner_health.open_gate():
                    self.notify("Docker works again: koi resumes runs.", kind="resume")
                    self.store.event("runner_gate", "opened: probe succeeded")
                    n = len(runner_health.cleanup_failed())
                    self.store.event("runner_gate", f"removed {n} failed container(s)")
            else:
                if detail:
                    state["reason"] = str(detail)[:200]
                runner_health.note_probe_failed(state, now)
                self.store.event("runner_gate", f"probe failed, next at {state.get('next_probe')}")
        except Exception as e:  # noqa: BLE001
            self.store.event("runner_gate", f"probe error: {type(e).__name__}: {e}")

    def _service_outage(self, run, stats, result: dict, hit: bool) -> bool:
        """An ended run (`hit`: on a usage limit) says whether its tool's AI service works. True = it ended on an
        outage: that tool starts no run for a while, which is told once per outage; any other end clears the wait."""
        tool, tid = run["tool"] or executors.DEFAULT, run["ticket_id"]
        if hit or not outage.found(stats, result):
            if outage.clear(self.store, tool):
                self.store.event("outage_gate", f"{tool}: over, run {run['id']} got through", tid)
            return False
        newest = max([run["id"], *(r["id"] for r in self.store.active_runs())])
        until, first = outage.note(self.store, tool, run["id"], newest, dt.datetime.now(dt.timezone.utc))
        why = " ".join((stats.text or stats.api_error or f"status {stats.api_status}").split())[:160]
        wait = f"{outage.text(tool)} ({why}). Its runs start again at {times.token(until)}"
        if first:
            self.notify(f"{wait[0].upper()}{wait[1:]}; koi retries by itself and no attempt is counted.", tid,
                        kind="ai_outage")
        self.store.event("outage_gate", wait, tid)
        self._decide("start", "wait", wait, tid)
        return True

    def _service_until(self, tool: str) -> dt.datetime | None:
        """When runs of a tool may start again after an outage of its AI service; None = now."""
        return outage.held_until(self.store, tool, dt.datetime.now(dt.timezone.utc))

    def _waits_for_service(self, t, tool: str | None) -> bool:
        """Hold a ticket whose next run would use a tool that waits out an outage."""
        until = self._service_until(tool) if tool else None
        if until is None:
            return False
        self._hold("ai_outage", outage.text(tool), t.id, clears_when=f"at {times.token(until)}",
                   data={"tool": tool, "until": until.isoformat()})
        return True

    def _next_tool(self, t, role: str, claude_paused: bool) -> str | None:
        """The AI tool a ticket's next run would use, the fallback while Claude's usage is paused; None without one."""
        if self.is_command_role(role):
            return None
        if claude_paused and not self.is_unmetered_by_claude(t, role) and (tool := self.fallback_tool(t, role)):
            return tool
        try:
            return self._tool(self._stage(t, role))
        except executors.UnknownExecutorError:
            return None  # starting it tells the person

    def running_for_gate(self) -> int:
        """Running agents the budget gate counts: all projects when the budget is shared, else this project."""
        if self.running_total is not None:
            return self.running_total()
        return len(self.store.active_runs())

    def note_gate(self, gate) -> None:
        """Record a budget gate evaluation: an event when the reason changes (not only its
        numbers) or an hour passed, and the usage-read warning.

        A single failed `/usage` read is normal (e.g. right after a reboot), so the warning waits for
        USAGE_WARN_AFTER consecutive failed reads; the first readable result clears it.
        """
        unknown = "usage unknown" in gate.reason
        misses = getattr(self.budget, "read_failures", 0)
        if unknown and misses >= USAGE_WARN_AFTER and not self._usage_warned:
            self._usage_warned = True
            self.notify("Can't read your Claude usage (`koi get usage` to check). Running 1 agent at a time "
                        "without the reserve. Log in with `claude` on this machine so koi can see your limits.",
                        kind="budget")
        elif not unknown and self._usage_warned:
            self._usage_warned = False
            self.notify("Claude usage is readable again. Normal budget limits apply.", kind="budget")
        if quiet_events.event(self.store, "budget", f"{gate.allowed}: {quiet_events.without_numbers(gate.reason)}",
                              gate.reason):
            billing = getattr(getattr(self.budget, "cfg", None), "billing", self.cfg.billing)  # may be shared
            text = speed.gate_text(speed.gate_info_of(gate, billing.max_parallel, self.running_for_gate()),
                                 with_resume=False, with_setting=False, raw=True)
            self._decide("pacing", f"{gate.allowed} slot(s)", text or gate.reason)
        self._note_timing()
        for warning in getattr(self.budget, "warnings", lambda: [])():
            key = f"warned:{dt.date.today()}:{warning.split()[0]}"
            if not self.store.get(key):
                self.store.set(key, "1")
                self.notify(f"Budget warning: {warning}", kind="budget")

    def _note_timing(self) -> None:
        """Log one event when a used window has no reset time (pacing falls to 1 agent) or its timing
        looks inconsistent; again only after the condition cleared in between."""
        check = getattr(self.budget, "unknown_reset_windows", None)
        u = self.budget.usage() if check and hasattr(self.budget, "usage") else None
        if u is None:
            return
        for kind, names, text in (
                ("unknown", check(u), "usage reset time unknown for {}: pacing to 1 agent"),
                ("inconsistent", self.budget.inconsistent_windows(u), "usage timing inconsistent for {}")):
            if names and not self._timing_warned.get(kind):
                self.store.event("usage_timing", text.format(", ".join(names)))
            self._timing_warned[kind] = bool(names)

    def _pause_on_limit(self, stats, tool: str | None = None) -> None:
        """A run ended on a usage limit: pause until that limit resets, even if `/usage` does not show it yet.
        The limit of a tool other than claude says nothing about Claude: it holds only that tool's runs."""
        if tool and self._tool_unmetered(tool):
            until = tool_hold.hold(self.store, tool)
            self.notify(f"{tool}: usage limit reached. Its runs start again at {times.token(until)}.", kind="pause")
            return
        if hasattr(self.budget, "note_live"):
            self.budget.note_live(stats.limit)
        gate = self.budget.gate(fresh=True)
        resume = gate.resume_at or (stats.limit.resets if stats.limit else None)
        now = dt.datetime.now(dt.timezone.utc)
        self._pause_for(f"usage limit hit ({gate.reason})", resume if resume and resume > now else None, gate,
                        pause_mod.claude_pause_tool(self.cfg) if self.cfg.billing.mode == "subscription" else None,
                        hit=True)

    def _pause_for(self, reason: str, resume_at: dt.datetime | None, gate=None, tool: str | None = None,
                   hit: bool = False) -> None:
        resume_at = resume_at or dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)
        try:
            prev = self.paused_until()
        except ValueError:
            prev = None
        fresh = prev is None or prev <= dt.datetime.now(dt.timezone.utc)
        self._set_pause(resume_at, gate, tool, hit)
        when = times.token(resume_at)
        self.notify(f"Pausing: {reason}. Resuming at {when}.", kind="pause")
        if fresh:
            self._decide("pacing", "pause", f"{reason}; resuming at {when}")
        if fresh:
            self.send_digest()

    def _set_pause(self, resume_at: dt.datetime, gate=None, tool: str | None = None, hit: bool = False) -> None:
        """Store a usage pause and why (for every surface), without a word to anyone."""
        self._store_pause(resume_at, pause_mod.info_of_gate(gate, resume_at, tool, hit))

    def renew_pause(self, gate) -> None:
        """While koi waits and `gate` still has no room: the stored sentence and resume time follow its reading,
        so they never disagree with the usage table. Quiet: a number that moved is no news."""
        info = pause_check.stored_info(self.store)
        until, new = pause_mod.renewed(info, self.paused_until(), gate, dt.datetime.now(dt.timezone.utc))
        if new != info:
            self._store_pause(until, new)

    def _store_pause(self, until: dt.datetime, info: dict) -> None:
        self.store.set("paused_until", until.astimezone(dt.timezone.utc).isoformat())
        self.store.set("pause_info", json.dumps(info))

    def _pause_goes_on(self) -> bool:
        """At the end of a usage pause: is there still no room? The end was an estimate and usage may have moved since,
        so wait on quietly instead of resuming and pausing again in the same tick."""
        gate = self.budget.gate()
        if gate.allowed > 0 or gate.resume_at is None or gate.resume_at <= dt.datetime.now(dt.timezone.utc):
            return False
        self._set_pause(gate.resume_at, gate,
                        pause_mod.claude_pause_tool(self.cfg) if self.cfg.billing.mode == "subscription" else None)
        self.store.event("budget", f"still waiting: {gate.reason}")
        return True

    # ------------------------------------------------------------------- runs

    def paused_until(self) -> dt.datetime | None:
        value = self.store.get("paused_until")
        return dt.datetime.fromisoformat(value) if value else None

    def is_paused(self) -> bool:
        """Human pause or usage pause (both stop AI stages; only the human pause stops command stages too)."""
        return self.store.get("paused") == "1" or self.usage_paused()

    def usage_paused(self) -> bool:
        """True while `paused_until` is in the future (waiting for tokens); a pause that expired is
        cleared here, or goes on when the budget still has no room."""
        until = self.paused_until()
        if until and dt.datetime.now(dt.timezone.utc) < until:
            return True
        if until and self._pause_goes_on():
            return True
        if until:
            self.store.set("paused_until", None)
            self.store.set("pause_info", None)
            self.notify("Resuming after the pause.", kind="resume")
        return False

    # ---------------------------------------------------------- workflow
