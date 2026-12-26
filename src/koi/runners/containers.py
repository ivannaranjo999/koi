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
RUN_PREFIX = "koi-run-"  # starts the name of every agent run container
RUN_LABEL = "koi.run=1"  # on every agent run container
_STOPPED = ("created", "exited", "dead")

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


def _ask(own: str, job: str | None = None) -> list[tuple[str, str, str, str]] | None:
    """`_containers` (of every job without `job`), but None when Docker did not answer."""
    which = ["--filter", f"label=koi.job={job}"] if job is not None else []
    fmt = '{{.Names}}\t{{.State}}\t{{.Label "koi.instance"}}\t{{.Label "koi.process"}}'
    try:
        proc = subprocess.run(["docker", "ps", "-a", "--filter", f"label=koi.owner={own}",
                               *which, "--format", fmt],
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
    return [name for name, _state, instance, pid in _containers(own, job)
            if not _in_use(name, instance, pid) and remove(name)]


def _in_use(name: str, instance: str, pid: str) -> bool:
    """Does a live koi process work with this container: this one's running command, or another process?"""
    if instance == INSTANCE:
        with _lock:
            return name in _active
    return _process_alive(pid)


def remove_stopped(own: str) -> list[str]:
    """Remove every ended or never started container of this owner that no live koi process uses. Only while no agent
    of the project works: the container of a run that just ended still holds its result."""
    return [name for name, state, instance, pid in _ask(own) or []
            if state in _STOPPED and not _in_use(name, instance, pid) and remove(name)]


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


# --- CPU and memory of running containers (T-524) --------------------------------------------------------------

_UNITS = {"b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
          "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}


def parse_percent(text: str) -> float | None:
    """`103.5%` as 103.5; None when it cannot be read (Docker prints `--` for a container that just ended)."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%\s*", text)
    return float(m[1]) if m else None


def parse_size(text: str) -> int | None:
    """`1.2GiB` or `640kB` in bytes; None when it cannot be read."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]+)\s*", text)
    unit = _UNITS.get(m[2].lower()) if m else None
    return round(float(m[1]) * unit) if unit else None


def parse_stats(output: str) -> dict[str, dict]:
    """Lines `name<TAB>103.5%<TAB>1.2GiB / 4GiB` as {name: {cpu, memory, limit}}: percent of one core, and bytes."""
    found = {}
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        name, cpu, usage = parts
        memory, _, limit = usage.partition("/")
        found[name] = {"cpu": parse_percent(cpu), "memory": parse_size(memory), "limit": parse_size(limit)}
    return found


def _docker(*args: str, timeout: int = 20) -> subprocess.CompletedProcess | None:
    """The ended command; None when Docker is missing or hangs."""
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def stats(names: list[str]) -> dict[str, dict] | None:
    """CPU and memory of these containers (`parse_stats`); None when Docker does not answer. Takes about 2 s."""
    if not names:  # without a name Docker would list every container of the machine
        return {}
    ask = ("stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}")
    proc = _docker(*ask, *names)
    if proc is not None and proc.returncode != 0 and len(names) > 1:  # one that is gone fails the call for all
        listed = _docker("ps", "--filter", f"label={RUN_LABEL}", "--format", "{{.Names}}")
        if listed is None or listed.returncode != 0:
            return None
        alive = set((listed.stdout or "").split())
        names = [n for n in names if n in alive]
        if not names:
            return {}
        proc = _docker(*ask, *names)
    if proc is None or proc.returncode != 0:
        return None
    return parse_stats(proc.stdout or "")


def prune_images() -> str:
    """Remove koi's untagged images older than a day; the space Docker says it got back, '' when none. Docker keeps an
    image that a container uses, and a younger one may belong to a build that still runs."""
    proc = _docker("image", "prune", "--force", "--filter", "label=koi.code", "--filter", "until=24h", timeout=300)
    m = re.search(r"reclaimed space:\s*(\S+)", proc.stdout or "") if proc and proc.returncode == 0 else None
    return m[1] if m and parse_size(m[1]) else ""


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
