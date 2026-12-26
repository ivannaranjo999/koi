"""A lock for machine-wide upkeep: every project has the job, only one does the shared work at a time. The lock ends
with the process that holds it, so a killed koi never blocks the next one."""
from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager

from koi import paths


@contextmanager
def hold(name: str) -> Iterator[bool]:
    """True while this caller has the lock `name`; False at once when another thread or process has it."""
    path = paths.state_dir() / f"{name}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
