"""A small worker pool for long non-AI commands (tests, rule commands, git refresh).

Workers only run `fn`; they never touch the Board or the Store. The engine thread calls `poll()` and does all
board/store changes. These jobs do not count in `store.active_runs()` or `billing.max_parallel`.
"""

from __future__ import annotations

import datetime as dt
import threading
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class Finished:
    key: str
    label: str
    ticket_id: str | None
    result: Any = None
    error: BaseException | None = None


class _Job:
    def __init__(self, key, fn, label, ticket_id):
        self.key, self.fn, self.label, self.ticket_id = key, fn, label, ticket_id
        self.state = "queued"
        self.started: str | None = None


class BackgroundPool:
    def __init__(self, max_workers: int = 2):
        self.max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}  # queued + running
        self._queue: list[_Job] = []
        self._done: list[Finished] = []
        self._threads: list[threading.Thread] = []
        self._active = 0

    def submit(self, key: str, fn: Callable[[], Any], *, label: str = "", ticket_id: str | None = None) -> bool:
        """Queue `fn`; False if `key` is already queued or running. Never blocks."""
        with self._lock:
            if key in self._jobs:
                return False
            job = _Job(key, fn, label, ticket_id)
            self._jobs[key] = job
            self._queue.append(job)
            self._spawn_locked()
        return True

    def _spawn_locked(self) -> None:
        while self._queue and self._active < self.max_workers:
            job = self._queue.pop(0)
            job.state = "running"
            job.started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            self._active += 1
            t = threading.Thread(target=self._work, args=(job,), daemon=True, name=f"koi-bg-{job.key}")
            self._threads.append(t)
            t.start()

    def _work(self, job: _Job) -> None:
        result, error = None, None
        try:
            result = job.fn()
        except BaseException as e:  # noqa: BLE001 - reported to the engine thread as `error`
            error = e
        with self._lock:
            self._jobs.pop(job.key, None)
            self._done.append(Finished(job.key, job.label, job.ticket_id, result, error))
            self._active -= 1
            self._threads = [t for t in self._threads if t.is_alive() and t is not threading.current_thread()]
            self._spawn_locked()

    def poll(self) -> list[Finished]:
        """Return and forget the jobs finished since the last call."""
        with self._lock:
            done, self._done = self._done, []
        return done

    def running(self) -> list[dict]:
        with self._lock:
            return [{"key": j.key, "label": j.label, "ticket_id": j.ticket_id, "state": j.state,
                     "started": j.started} for j in self._jobs.values()]

    def is_running(self, key: str) -> bool:
        with self._lock:
            return key in self._jobs

    def drop_queued(self, key: str) -> bool:
        """End a job that still waits for a worker: `poll` returns it with an error. False when it is not waiting."""
        with self._lock:
            job = next((j for j in self._queue if j.key == key), None)
            if job is None:
                return False
            self._queue.remove(job)
            self._jobs.pop(key, None)
            self._done.append(Finished(job.key, job.label, job.ticket_id, error=RuntimeError("dropped before it started")))
        return True

    def cancel_all(self, stop: Callable[[str], None], join_s: float = 2.0) -> None:
        """Drop queued jobs, call `stop(key)` for each running job, then join briefly (daemon threads)."""
        with self._lock:
            for job in self._queue:
                self._jobs.pop(job.key, None)
            self._queue.clear()
            running = [j.key for j in self._jobs.values()]
            threads = list(self._threads)
        for key in running:
            try:
                stop(key)
            except Exception:  # noqa: BLE001 - a failing stop must not block shutdown
                pass
        for t in threads:
            t.join(timeout=join_s / max(1, len(threads)))
