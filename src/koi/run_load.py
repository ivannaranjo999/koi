"""CPU and memory of the running agent containers (T-524), for the run view of the dashboard.

The dashboard has no Docker, so the supervisor asks and puts the answer into state.json (`run_load`). `docker stats`
takes about 2 s and may hang, so a thread does it. The two may run different koi versions: a missing key shows nothing."""

from __future__ import annotations

import datetime as dt
import sys
import threading
import time
from collections.abc import Iterable

from koi.runners import containers

SCAN_SECONDS = 10
STALE_SECONDS = 60  # an older reading says nothing about now
GIB, MIB = 1024**3, 1024**2

Run = tuple[str, int, str]  # (project, run id, container name)


def in_containers(project: str, rows: Iterable) -> list[Run]:
    """The active runs (rows of the store) that have a container. A run that is still starting has no handle yet, and
    one from before a change of runner.kind has a process id."""
    return [(project, r["id"], r["handle"]) for r in rows if str(r["handle"] or "").startswith(containers.RUN_PREFIX)]


# --------------------------------------------------------------- supervisor (host)
class LoadScan:
    def __init__(self) -> None:
        self._runs: list[Run] = []  # active at the last refresh
        self._read: tuple[str, dict[str, dict]] | None = None  # (ISO time, container name -> numbers), swapped whole
        self._thread: threading.Thread | None = None
        self._last: float | None = None

    def refresh(self, runs: list[Run]) -> None:
        """Start a scan when the last one is older than SCAN_SECONDS and has ended; never waits for it."""
        self._runs = list(runs)
        now = time.monotonic()
        if not runs or (self._thread and self._thread.is_alive()) or (
                self._last is not None and now - self._last < SCAN_SECONDS):
            return
        self._last = now
        self._thread = threading.Thread(target=self._scan, args=([name for _p, _id, name in runs],),
                                        name="koi-run-load", daemon=True)
        self._thread.start()

    def _scan(self, names: list[str]) -> None:
        try:
            found = containers.stats(names)
        except Exception as e:  # noqa: BLE001 - the last reading stays until it is stale
            print(f"[koi] reading the load of agent containers failed: {e}", file=sys.stderr, flush=True)
            return
        if found is not None:
            self._read = (dt.datetime.now(dt.timezone.utc).isoformat(), found)

    def state(self) -> dict:
        """The part of state.json; nothing without a reading of a run that is still active."""
        if self._read is None:
            return {}
        at, found = self._read
        projects: dict[str, dict[str, dict]] = {}
        for project, run_id, name in self._runs:
            if name in found:
                projects.setdefault(project, {})[str(run_id)] = found[name]
        return {"run_load": {"at": at, "projects": projects}} if projects else {}


# ------------------------------------------------------- dashboard (maybe in a container)
def _number(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def words(load: dict) -> str:
    """`CPU 103% · 1.2 of 4 GiB`; a value Docker did not give is left out."""
    cpu, memory, limit = (load.get(k) for k in ("cpu", "memory", "limit"))
    parts = [f"CPU {cpu:.0f}%"] if cpu is not None else []
    if memory is not None and limit:
        size, unit = (GIB, "GiB") if limit >= GIB else (MIB, "MiB")
        parts.append(f"{_number(memory / size)} of {_number(limit / size)} {unit}")
    return " · ".join(parts)


def text(state: dict, project: str, run_id: int, now: dt.datetime | None = None) -> str:
    """The words for one run from state.json; empty when there is no reading or it is stale."""
    try:
        data = state["run_load"]
        age = (now or dt.datetime.now(dt.timezone.utc)) - dt.datetime.fromisoformat(data["at"])
        if age.total_seconds() > STALE_SECONDS:
            return ""
        return words(data["projects"][project][str(run_id)])
    except (KeyError, TypeError, ValueError, AttributeError):  # another koi version, or no reading of this run
        return ""
