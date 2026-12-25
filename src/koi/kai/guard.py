"""Runs inside koi-kai: ends when a secret file of KOI_HOME can be read, and the container ends with it.

A cover can be lost while kAI runs: a new project adds a `.env`, or an editor on the host replaces a hidden
file by rename (Linux then drops the mount over it). `session.sh` stops the container when this process ends
for any reason, so a crash here is safe too. Prints file names, never content.
"""
from __future__ import annotations

import os
import stat
import sys
import time
from pathlib import Path
from typing import Callable

from koi.kai import mounts

INTERVAL = 2.0


def _only_placeholders(data: bytes) -> bool:
    """Comments, blank lines and empty `KEY=` lines: koi's own template for a new project."""
    for raw in data.splitlines():
        line = raw.strip()
        if not line or line.startswith(b"#"):
            continue
        _, sep, value = line.partition(b"=")
        if not sep or value.strip().strip(b"\"'"):
            return False
    return True


def is_exposed(path: Path) -> bool:
    """True when `path` shows something. What cannot be checked counts as exposed; a missing file does not."""
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):  # a pipe can hand out secrets, and reading it could block
            return True
        if info.st_size == 0:
            return False
        return path.name.endswith(".tar.gz") or not _only_placeholders(path.read_bytes())
    except FileNotFoundError:
        return False
    except OSError:
        return True


def exposed() -> list[Path]:
    return [p for p in mounts.secret_files() if is_exposed(p)]


def watch(once: bool = False, sleep: Callable[[float], None] = time.sleep) -> int:
    """Check every INTERVAL seconds. Returns 1 as soon as a secret is visible (0 only with `once`)."""
    while True:
        found = exposed()
        if found:
            print("koi-kai: stopping, these files must be hidden but can be read: "
                  + ", ".join(map(str, found)), file=sys.stderr, flush=True)
            return 1
        if once:
            return 0
        sleep(INTERVAL)


if __name__ == "__main__":
    raise SystemExit(watch(once="--once" in sys.argv[1:]))
