"""What koi works on right now: the one list behind the queue, the cards and `koi status` (T-441, docs/queue.md)."""

from __future__ import annotations

import datetime as dt
import json
from contextlib import contextmanager

from koi import activities, deploys, jobs
from koi import queue as queue_mod
from koi.engine_parts import run_watch


class ActivityMixin:
    _steps: tuple[dict, ...] = ()  # what blocks the engine thread now (a push, an idle job)
    watched_at: dt.datetime | None = None  # when `run_watch` last looked at the running agents
    _shows_queue = False  # this process runs the loop and owns the saved queue; a CLI command must not change it

    def activities(self) -> list[dict]:
        """Every running activity (`activities.row`): agent runs first, then the work without AI."""
        status = {t.id: t.status for t in self.board.tickets()}
        rows = []
        for r in self.store.active_runs():
            tid, ai = r["ticket_id"], not self.is_command_role(r["role"])
            kind = r["role"] if ai else status.get(tid) or r["role"]  # a command stage is named by its id
            rows.append(activities.row(f"run:{r['id']}", kind, tid, since=r["started_at"], ai=ai, model=r["model"]))
        rows.sort(key=lambda r: not r["ai"])
        for j in self.background.running():
            if j["state"] != "running":  # it waits for a free worker
                continue
            kind, tid = activities.kind_of(j["key"]), j["ticket_id"]
            if j["key"].startswith("mcp:"):  # a server check: the ticket itself still waits
                tid = None
            ids = (self._merges.get(tid) or {}).get("members") or [tid] if kind == "merge" else [tid]
            rows += [activities.row(j["key"], kind, i, j["key"].partition(":")[2], j["started"]) for i in ids]
        for env in deploys.known(self.store):
            state = deploys.load(self.store, env)
            if state.get("state") == "running":
                rows.append(activities.row(f"deploy:{env}", "deploy", None, f"deploy-{env}", state.get("started")))
        rows += [activities.row(f"job:{name}", "job", None, name, since) for name, since in jobs.working(self)]
        return rows + list(self._steps)

    def watch_runs(self) -> None:
        """Warn when a running agent loops or is stuck; trouble with watching never stops the tick."""
        try:
            run_watch.tick(self)
        except Exception as e:  # noqa: BLE001
            run_watch.failed(self, e)

    def busy_tickets(self) -> set[str]:
        """Tickets whose branch something still needs: what runs now, every merge in flight (also parked, landing, or
        with this ticket as a member), and jobs that wait for a worker or whose result is not read yet."""
        ids = {r["ticket_id"] for r in self.activities() if r["ticket_id"]} | set(self._merges_in_flight())
        ids |= {m for c in self._merges.values() for m in c.get("members") or []}
        return ids | set(self._refreshing) | set(self._checks)

    @contextmanager
    def showing(self, kind: str, tickets: list[str] | None = None, name: str = ""):
        """Around a step that blocks the loop: the saved queue lists it at once, not only after the tick."""
        now, before = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), self._steps
        key = f"step:{kind}:{name or ','.join(tickets or [])}"
        self._steps = (*before, *(activities.row(key, kind, i, name, now) for i in tickets or [None]))
        self.show_running()
        try:
            yield
        finally:
            self._steps = before
            self.show_running()

    def show_running(self) -> None:
        """Put what runs now into the saved queue snapshot; the rest of it stays as the last tick wrote it."""
        if not self._shows_queue:
            return
        try:
            if (snap := queue_mod.load(self.store)) is not None:
                titles = {t.id: t for t in self.board.tickets()}
                self.store.set("queue", json.dumps(queue_mod.with_running(snap, titles, self.activities())))
        except Exception as e:  # noqa: BLE001 - a display never stops the work
            self.store.event("queue_error", f"{type(e).__name__}: {e}")
