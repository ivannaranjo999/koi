"""Stops the work on a ticket that a person closed, paused or moved away (T-469). The rules are in `koi.person_stop`.

Every way to end a ticket goes through here: whoever changes the status only writes the ticket, the next tick stops
its agent or command run, its full check and its merge tests."""

from __future__ import annotations

import shutil
from contextlib import contextmanager
from pathlib import Path

from koi import person_stop, run_recovery
from koi.board import BrokenTicketError, Ticket

JOB_NAMES = {"merge": "merge", "rules": "merge", "check": "check"}  # background key -> `run_command` job name


class PersonStopsMixin:
    def _person_stop(self, tid: str | None) -> str | None:
        """Why nobody should work on this ticket now (a person's decision), read fresh from the board."""
        try:
            return person_stop.reason(self.board.get(tid), self.cfg.workflow) if tid else None
        except (KeyError, BrokenTicketError):
            return None

    @contextmanager
    def _holding_person(self):
        """Inside, koi cannot move a ticket away from where a person just put it (`Board.keep_status`)."""
        before, self.board.keep_status = self.board.keep_status, self._person_holds
        try:
            yield
        finally:
            self.board.keep_status = before

    def _person_holds(self, t: Ticket) -> bool:
        return person_stop.reason(t, self.cfg.workflow) is not None

    def stop_by_person(self) -> None:
        """Every tick, before the ended runs are read."""
        for run in self.store.active_runs():
            if not run["handle"] or not self._person_stop(run["ticket_id"]):  # no handle: `check_runs` ends it
                continue
            if self.runner.poll(run["handle"], Path(run["workdir"] or ".")).running:  # else `check_runs` takes it
                self.stop_run(run)
                self._integrate_pending(run["ticket_id"])
        for job in self.background.running():
            kind, _, tid = job["key"].partition(":")
            if kind not in JOB_NAMES:
                continue
            members = (self._merges.get(tid) or {}).get("members") if kind != "check" else None
            whys = [(m, self._person_stop(m)) for m in members or [tid]]  # tickets that ship together: any of them
            why = next((w if m == tid else f"{w} ({m})" for m, w in whys if w), None)
            if why or job["key"] in self._stopped_jobs:
                # Again every tick until it ended: its command may not have started yet (or it has several).
                self._stopped_jobs.setdefault(job["key"], why)
                if not self.background.drop_queued(job["key"]):
                    getattr(self.runner, "stop_command", lambda name: None)(f"{JOB_NAMES[kind]}-{tid}")

    def stop_run(self, run) -> None:
        """Stop a working agent for a reason of koi or a person: its work is kept, no attempt is counted."""
        if not run["handle"]:
            run_recovery.end_cut_start(self, run)
            return
        self.runner.stop(run["handle"])
        self.finish_run(run, interrupted=True)

    def _finish_stopped_job(self, fin, why: str) -> None:
        """The check or merge ended because it was stopped: its result says nothing about the code."""
        kind, _, tid = fin.key.partition(":")
        what = "full check" if kind == "check" else "merge"
        if kind == "check":
            self._checks.discard(tid)
        elif ctx := self._merges.pop(tid, None):
            shutil.rmtree(ctx["ws"], ignore_errors=True)
        self._retry_held()
        try:
            self.board.update(tid, log=f"{what} stopped: {why}")
        except (KeyError, BrokenTicketError):  # deleted or broken by hand: the other finished jobs still count
            pass
        self.store.event("work_stopped", f"{what} stopped: {why}", tid)
        self.notify(f"{tid}: {what} stopped: {why}.", tid, kind="interrupted", push=False)
        self._integrate_pending(tid)

    def _finish_held_run(self, run, t: Ticket, stats, result: dict, why: str, ended: bool) -> None:
        """A run ended on a ticket a person took away: keep what it did, but nothing follows from it. `ended`: it
        came to its own end just then, so its result counts; else koi (or someone else) stopped it."""
        tid, role = t.id, run["role"]
        if not ended:
            text = f"stopped: {why}"
            self.store.update_run(run["id"], status="interrupted", outcome=text)
            self.board.update(tid, log=f"{role}: run {run['id']} {text}")
            self.store.event("run_interrupted", f"{role} run {run['id']} {text}", tid)
            self.notify(f"{tid}: {role} run {run['id']} {text}. Its work so far is kept.", tid,
                        kind="interrupted", push=False)
            return
        ok = not stats.is_error and result.get("status") == "success"
        outcome = "max_turns" if stats.subtype == "error_max_turns" else str(result.get("status") or "no_result")
        self.store.update_run(run["id"], status="finished" if ok else "failed", outcome=outcome)
        self._once("event", lambda: self.store.event(
            "run_finished", f"{role} run {run['id']}: {outcome} (${stats.cost_usd:.2f})", tid))
        self.board.update(tid, log=f"{role}: run {run['id']} ended ({outcome}); no next stage: {why}")
        self._record_extras(run, t, result)
        if ok:
            self._once("brain", lambda: self.stage_brain(tid, Path(run["workdir"]) / "out" / "brain", role))
