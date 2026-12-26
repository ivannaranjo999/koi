"""Docker infrastructure health: tell "Docker cannot start containers" from a ticket's own failure (no AI).

No engine import. Every subprocess call goes through an injectable `run` (default: `subprocess.run`,
looked up at call time) so tests never call Docker. The machine-wide gate (one Docker per machine, shared by
all projects) lives in `paths.runner_gate_json()`."""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from koi import paths
from koi.runners import containers

KINDS = ("daemon_down", "network", "image_missing", "no_space", "permission", "cgroup", "runtime")
PREFIXES = (containers.RUN_PREFIX, "koi-verify-", "koi-probe-")
BACKOFF_MINUTES = (1, 2, 4, 8, 15)


@dataclass
class InfraProblem:
    kind: str
    reason: str
    hint: str


class InfraError(RuntimeError):
    def __init__(self, problem: InfraProblem, message: str | None = None):
        super().__init__(message or f"docker infrastructure problem ({problem.kind}): {problem.reason}")
        self.problem = problem


# (kind, substrings: any matches, hint)
_TABLE = (
    ("daemon_down", ("cannot connect to the docker daemon", "is the docker daemon running"),
     "start Docker, e.g. `sudo systemctl start docker`"),
    ("network", ("failed to set up container networking", "veth", "failed to create endpoint", "iptables"),
     "restart Docker; if the kernel was updated, reboot"),
    ("image_missing", ("no such image", "unable to find image", "pull access denied"), "run `koi system image build`"),
    ("no_space", ("no space left on device",), "free disk space, e.g. `docker system prune`"),
    ("cgroup", ("cgroup",), "restart Docker; check the cgroup setup of the host"),
    ("runtime", ("oci runtime create failed", "error response from daemon"), "restart Docker and retry"),
)
_PERMISSION_HINT = "add your user to the docker group"


def is_name_conflict(text: str) -> bool:
    """Docker's `Conflict. The container name "/x" is already in use by container ...`: Docker itself works; the
    name is held by a leftover or by another job (T-458)."""
    low = (text or "").lower()
    return "the container name" in low and "is already in use" in low


def classify(text: str) -> InfraProblem | None:
    low = (text or "").lower()
    if not low.strip() or is_name_conflict(low):
        return None
    kind = hint = None
    if "permission denied" in low and "docker.sock" in low:
        kind, hint = "permission", _PERMISSION_HINT
    else:
        for k, needles, h in _TABLE:
            if any(n in low for n in needles):
                kind, hint = k, h
                break
    if kind is None:
        return None
    needles = ("docker.sock",) if kind == "permission" else dict((k, n) for k, n, _ in _TABLE)[kind]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    reason = next((ln for ln in lines if any(n in ln.lower() for n in needles)), lines[0])
    return InfraProblem(kind, reason[:160], hint)


def infra_result(code: int, output: str) -> InfraProblem | None:
    """A test command's result is infra only when `docker run` itself failed: exit 125 (docker's own error exit;
    126/127 and others belong to the command) and the output names a Docker problem. Failing tests never are."""
    return classify(output) if code == 125 else None


def kernel_mismatch(release: str | None = None, modules_root: Path = Path("/lib/modules")) -> str | None:
    if not sys.platform.startswith("linux"):
        return None
    release = release or os.uname().release
    try:
        if not modules_root.is_dir():
            return None
        entries = sorted(p.name for p in modules_root.iterdir())
    except OSError:
        return None
    if not entries or release in entries:
        return None
    return (f"running kernel {release} has no modules in {modules_root} (installed: {', '.join(entries)}): reboot")


def hint_for(problem: InfraProblem) -> str:
    if problem.kind == "network" and kernel_mismatch():
        return "the kernel was updated without a reboot: reboot the machine"
    return problem.hint


def _tail(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1][:160] if lines else "no output"


def probe(image: str, run=None, timeout: int = 60) -> tuple[bool, str]:
    run = run or subprocess.run
    name = f"koi-probe-{os.getpid()}-{secrets.token_hex(3)}"  # the pid survives a self-restart
    try:
        proc = run(["docker", "run", "--rm", "--name", name, "--network", "bridge", image, "true"],
                   capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=30)
        except Exception:
            pass
        return False, f"timed out after {timeout}s"
    except Exception as e:  # docker missing, etc.
        return False, str(e)[:160]
    if proc.returncode == 0:
        return True, "ok"
    problem = classify(proc.stderr or "")
    return False, problem.reason if problem else _tail(proc.stderr)


def cleanup_failed(run=None) -> list[str]:
    run = run or subprocess.run
    try:
        proc = run(["docker", "ps", "-a", "--format", "{{.Names}} {{.State}}"], capture_output=True, text=True, timeout=30)
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    removed = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[0].startswith(PREFIXES):
            continue
        name, state = parts[0], parts[1].lower()
        if state == "created" or (state == "exited" and name.startswith(("koi-verify-", "koi-probe-"))):
            try:
                r = run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=30)
            except Exception:
                continue
            if r.returncode == 0:
                removed.append(name)
    return removed


# --- machine-wide gate -------------------------------------------------------------------------------------

def load_gate() -> dict:
    try:
        data = json.loads(paths.runner_gate_json().read_text())
    except (OSError, ValueError):
        return {"closed": False}
    return data if isinstance(data, dict) else {"closed": False}


def _save(state: dict) -> None:
    p = paths.runner_gate_json()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    os.replace(tmp, p)


def _iso(t: dt.datetime) -> str:
    return t.isoformat()


def _when(value) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def delay(failures: int) -> dt.timedelta:
    """The wait after `failures` more failures in a row; the AI service gate (`koi.outage`) grows the same way."""
    return dt.timedelta(minutes=BACKOFF_MINUTES[min(max(failures, 0), len(BACKOFF_MINUTES) - 1)])


def close_gate(problem: InfraProblem, now: dt.datetime) -> bool:
    """Close the gate; True only when it was open (the caller notifies once). Repeated calls refresh the reason."""
    old = load_gate()
    was_open = not old.get("closed")
    state = {"closed": True, "kind": problem.kind, "reason": problem.reason, "hint": hint_for(problem),
             "since": _iso(now) if was_open else old.get("since", _iso(now)),
             "next_probe": _iso(now + delay(0)) if was_open else old.get("next_probe", _iso(now + delay(0))),
             "failures": 0 if was_open else int(old.get("failures", 0))}
    _save(state)
    return was_open


def open_gate() -> bool:
    """Open the gate; True when it was closed."""
    was_closed = bool(load_gate().get("closed"))
    if was_closed or paths.runner_gate_json().exists():
        _save({"closed": False})
    return was_closed


def probe_due(state: dict, now: dt.datetime) -> bool:
    if not state.get("closed"):
        return False
    due = _when(state.get("next_probe"))
    return due is None or now >= due


def note_probe_failed(state: dict, now: dt.datetime) -> None:
    """A probe failed while closed: back off (1, 2, 4, 8, then every 15 minutes) and persist."""
    failures = int(state.get("failures", 0)) + 1
    state["failures"] = failures
    state["next_probe"] = _iso(now + delay(failures))
    _save(state)
