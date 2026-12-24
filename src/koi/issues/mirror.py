"""Keep one issue per ticket current on an issue tracker (T-223).

Pure logic: no engine. `notify` marks a ticket dirty (no I/O); `flush` renders
dirty tickets and hands the provider calls to one worker thread, so a caller
never waits on HTTP. Only issues listed in `issue_map` are touched, and only
when their body still carries this ticket's marker.
"""
from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
from typing import Any, Callable

from koi.board import CLOSED

from .providers import ProviderError

DEBOUNCE = 30.0
BACKOFF_BASE = 30.0
BACKOFF_CAP = 3600.0
PLAN_LINES = 20


def backoff(fail_count: int) -> float:
    """30 s, 1 min, 2 min, ... capped at 1 h."""
    return min(BACKOFF_BASE * (2 ** min(max(fail_count - 1, 0), 20)), BACKOFF_CAP)


def _section(body: str, name: str) -> str:
    m = re.search(rf"^##\s+{re.escape(name)}\s*$(.*?)(?=^##\s|\Z)", body or "", re.S | re.M | re.I)
    return m.group(1).strip() if m else ""


class Mirror:
    def __init__(self, store, provider, prefix: str = "koi",
                 clock: Callable[[], float] = time.time):
        self.store = store
        self.provider = provider
        self.prefix = prefix
        self.clock = clock
        self._dirty: set[str] = set()
        self._force: set[str] = set()
        self._busy: set[str] = set()
        self._lock = threading.RLock()
        self._q: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None

    # rendering ----------------------------------------------------------
    @staticmethod
    def marker(ticket_id: str) -> str:
        return f"<!-- koi:{ticket_id} -->"

    def render(self, ticket, extras: dict[str, Any] | None = None):
        """-> (title, body, labels, closed). extras: plan, branch, pr, commit, release."""
        extras = extras or {}
        status = ticket.status
        out = [self.marker(ticket.id), "", f"**Status:** {status}"]
        goal = _section(ticket.body, "Goal")
        if goal:
            out += ["", "## Goal", goal]
        plan = str(extras.get("plan") or "").splitlines()[:PLAN_LINES]
        if any(ln.strip() for ln in plan):
            out += ["", "## Plan", "\n".join(plan).strip()]
        boxes = []
        for ln in _section(ticket.body, "Acceptance criteria").splitlines():
            m = re.match(r"\s*[-*]\s+(?:\[([ xX])\]\s*)?(.*)", ln)
            if m:
                boxes.append(f"- [{'x' if (m.group(1) or ' ') in 'xX' else ' '}] {m.group(2)}")
        if boxes:
            out += ["", "## Acceptance criteria", *boxes]
        links = []
        for key, label in (("branch", "Branch"), ("pr", "PR"), ("commit", "Commit"),
                           ("release", "Release")):
            val = extras.get(key) or ticket.meta.get(key)
            if val:
                links.append(f"- {label}: {val}")
        if links:
            out += ["", "## Links", *links]
        labels = [self.prefix, f"{self.prefix}:{status}"]
        return f"{ticket.id}: {ticket.title}", "\n".join(out) + "\n", labels, status in CLOSED

    @staticmethod
    def _hash(title, body, labels, closed) -> str:
        return hashlib.sha256(json.dumps([title, body, labels, closed]).encode()).hexdigest()

    # public -------------------------------------------------------------
    def notify(self, ticket_id: str) -> None:
        with self._lock:
            self._dirty.add(ticket_id)

    def resync_all(self, tickets) -> None:
        """Mark everything dirty and ignore debounce/backoff (for `koi system issues sync`)."""
        with self._lock:
            for t in tickets:
                self._dirty.add(t.id)
                self._force.add(t.id)

    def flush(self, tickets, now: float | None = None, wait: bool = False,
              extras: Callable[[Any], dict] | None = None) -> None:
        """Queue due updates. `tickets`: iterable of Ticket; `extras(ticket)`: render extras."""
        try:
            now = self.clock() if now is None else now
            by_id = {t.id: t for t in tickets}
            with self._lock:
                todo = sorted(i for i in self._dirty if i in by_id and i not in self._busy)
            for tid in todo:
                with self._lock:
                    force = tid in self._force
                    row = self.store.issue_map_get(tid)
                    if not force and row:
                        if row["last_sync"] and now - row["last_sync"] < DEBOUNCE:
                            continue
                        if row["next_try"] and now < row["next_try"]:
                            continue
                    self._dirty.discard(tid)
                    self._force.discard(tid)
                    self._busy.add(tid)
                try:
                    rendered = self.render(by_id[tid], extras(by_id[tid]) if extras else {})
                except Exception as e:  # noqa: BLE001
                    self._release(tid)
                    self._event(tid, f"issue mirror: render failed: {e}")
                    continue
                self._submit(tid, rendered, force, now)
            if wait:
                self._q.join()
        except Exception as e:  # noqa: BLE001
            self._event(None, f"issue mirror: flush failed: {e}")

    # internals ----------------------------------------------------------
    def _release(self, tid):
        with self._lock:
            self._busy.discard(tid)

    def _event(self, tid, msg):
        try:
            with self._lock:
                self.store.event("issue_mirror", msg[:300], tid)
        except Exception:  # noqa: BLE001
            pass

    def _submit(self, tid, rendered, force, now):
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, daemon=True,
                                                name="koi-issue-mirror")
                self._worker.start()
        self._q.put((tid, rendered, force, now))

    def _run(self):
        while True:
            tid, rendered, force, now = self._q.get()
            try:
                self._sync(tid, rendered, force, now)
            except Exception as e:  # noqa: BLE001
                self._event(tid, f"issue mirror: unexpected error: {e}")
            finally:
                self._release(tid)
                self._q.task_done()

    def _fail(self, tid, e: ProviderError, now, row):
        n = ((row or {}).get("fail_count") or 0) + 1
        retryable = bool(getattr(e, "retryable", False))
        delay = backoff(n) if retryable else BACKOFF_CAP
        with self._lock:
            self.store.issue_map_set(tid, fail_count=n, next_try=now + delay)
            if retryable:
                self._dirty.add(tid)
        if not retryable or n == 1:
            what = f"retry in {int(delay)}s" if retryable else "permanent failure"
            self._event(tid, f"issue mirror: {what}: {e}")

    def _sync(self, tid, rendered, force, now):
        title, body, labels, closed = rendered
        h = self._hash(title, body, labels, closed)
        marker = self.marker(tid)
        with self._lock:
            row = self.store.issue_map_get(tid)
        try:
            number = row["number"] if row else None
            if number is None and (force or (row and row["fail_count"])):
                ref = self.provider.find_marker(marker)  # lost row or a create that timed out
                if ref:
                    number = ref.number
                    with self._lock:
                        self.store.issue_map_set(
                            tid, provider=getattr(self.provider, "kind", None),
                            number=ref.number, url=ref.url, last_hash=None)
                        row = self.store.issue_map_get(tid)
            if number is None:
                self.provider.ensure_labels(labels)
                ref = self.provider.create(title, body, labels)
                with self._lock:  # remember it before anything else can fail
                    self.store.issue_map_set(
                        tid, provider=getattr(self.provider, "kind", None), number=ref.number,
                        url=ref.url, last_hash=None, last_sync=now)
                if closed:
                    self.provider.update(ref.number, closed=True)
                with self._lock:
                    self.store.issue_map_set(tid, last_hash=h, fail_count=0, next_try=None)
                return
            if row["last_hash"] == h and not force:
                with self._lock:
                    self.store.issue_map_set(tid, last_sync=now, fail_count=0, next_try=None)
                return
            current = self.provider.get(number)
            problem = None
            if current is None:
                problem = f"issue #{number} not found; skipped"
            elif marker not in (current.get("body") or ""):
                problem = f"issue #{number} has no marker for {tid}; not touched"
            if problem:
                self._event(tid, f"issue mirror: {problem}")
                with self._lock:
                    self.store.issue_map_set(tid, last_sync=now, next_try=now + BACKOFF_CAP)
                return
            if row["last_hash"] != h:
                self.provider.ensure_labels(labels)
                self.provider.update(number, title=title, body=body, labels=labels, closed=closed)
            with self._lock:
                self.store.issue_map_set(tid, last_hash=h, last_sync=now, fail_count=0,
                                         next_try=None)
        except ProviderError as e:
            self._fail(tid, e, now, row)
