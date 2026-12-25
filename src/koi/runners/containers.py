"""Names and ownership of the containers koi starts (T-458): which container belongs to which job, project and koi
install, and which one an earlier koi process left behind. No engine import.

Ticket ids and run ids repeat between projects, so a name carries a scope (project + a hash of KOI_HOME and the
project). Labels say who made a container; only a container whose labels match the exact owner and job is removed."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import subprocess
import threading

from koi import paths

# New in every koi process, also after the self-restart, which keeps the pid (`os.execv`).
INSTANCE = secrets.token_hex(6)

_lock = threading.Lock()
_active: dict[str, tuple[str, str]] = {}  # container name -> (owner, job) of commands running in this process


def owner(project: str) -> str:
    """`<project>-<hash>`: unique per project and koi install, valid inside a container name."""
    digest = hashlib.sha256(f"{paths.home().resolve()}\0{project}".encode()).hexdigest()[:8]
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "-", project)[:30].strip("-.")
    return f"{slug}-{digest}" if slug else digest


def container_name(prefix: str, own: str, job: str) -> str:
    return f"{prefix}{own}-{re.sub(r'[^a-zA-Z0-9_.-]+', '-', job)}"


def fresh(name: str) -> str:
    """Another name for the same job, when the normal one is taken by a container koi may not remove."""
    return f"{name}-{secrets.token_hex(4)}"


def labels(own: str, job: str) -> list[str]:
    return ["--label", f"koi.owner={own}", "--label", f"koi.job={job}",
            "--label", f"koi.instance={INSTANCE}", "--label", f"koi.process={os.getpid()}"]


def remove(name: str) -> bool:
    try:
        return subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _process_alive(pid: str) -> bool:
    """Is `pid` another live process? Our own pid with another instance is this process before its restart."""
    if not pid.isdigit() or int(pid) == os.getpid():
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:  # it exists but is not ours to signal
        pass
    return True


def run_job(run_id: int) -> str:
    """The job name of an agent run."""
    return f"run-{run_id}"


def _containers(own: str, job: str) -> list[tuple[str, str, str, str]]:
    """(name, state, instance, pid) of every container of exactly this owner and job; none when Docker fails."""
    return _ask(own, job) or []


def _ask(own: str, job: str) -> list[tuple[str, str, str, str]] | None:
    """`_containers`, but None when Docker did not answer."""
    fmt = '{{.Names}}\t{{.State}}\t{{.Label "koi.instance"}}\t{{.Label "koi.process"}}'
    try:
        proc = subprocess.run(["docker", "ps", "-a", "--filter", f"label=koi.owner={own}",
                               "--filter", f"label=koi.job={job}", "--format", fmt],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    rows = [line.split("\t") for line in (proc.stdout or "").splitlines()]
    return [(r[0], r[1].lower(), r[2], r[3]) for r in rows if len(r) == 4]


def remove_leftover_commands(own: str, job: str) -> list[str]:
    """Remove this job's containers of an earlier koi process. One of a live koi process stays: this one's while
    its command runs, or another's (e.g. a CLI command next to `koi up`)."""
    removed = []
    for name, _state, instance, pid in _containers(own, job):
        if instance == INSTANCE:
            with _lock:
                if name in _active:
                    continue
        elif _process_alive(pid):
            continue
        if remove(name):
            removed.append(name)
    return removed


def remove_leftover_run(own: str, job: str) -> list[str]:
    """Remove ended containers of an agent run; a running agent is never touched."""
    return [name for name, state, _i, _p in _containers(own, job)
            if state not in ("running", "restarting", "paused") and remove(name)]


def remove_run(own: str, job: str) -> list[str]:
    """Remove every container of an agent run, a working one too: koi was killed before it saved the run's handle, so
    nobody would ever read its result. RuntimeError when Docker cannot say or do it: the agent may still work."""
    found = _ask(own, job)
    if found is None:
        raise RuntimeError("Docker did not answer")
    names = [name for name, *_ in found]
    for name in names:
        if not remove(name):
            raise RuntimeError(f"could not remove container {name}")
    return names


# --- commands running in this process ------------------------------------------------------------------------

def claim(name: str, own: str, job: str) -> str:
    """Register a command container and return its name: another one when a running command holds `name`."""
    with _lock:
        if name in _active:
            name = fresh(name)
        _active[name] = (own, job)
        return name


def release(name: str) -> None:
    with _lock:
        _active.pop(name, None)


def active(own: str, job: str | None = None) -> list[str]:
    with _lock:
        return [n for n, (o, j) in _active.items() if o == own and job in (None, j)]
