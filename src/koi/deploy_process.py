"""One command with the user's keys as a detached process on the host (T-461). No Engine, no store, no AI.

Used by deploys and health checks (`koi.deploys`) and by fetches of remote data (`koi.remote_data`).
Never through a runner: with Docker that would be the agent image, and agents never get the keys these commands use.
Each command runs in a session of its own, so it outlives a restart of koi. A small script writes `<step>.pid`,
`<step>.log` and `<step>.exit` into the given folder; koi only looks at those files and never waits.
"""
from __future__ import annotations

import os
import shlex
import signal
import subprocess
import time
from pathlib import Path
from typing import Iterable, NamedTuple

from koi.config import SECRET_NAMES

HEALTH_EVERY_S = 5
STOP_WAIT_S = 5.0  # between SIGTERM and SIGKILL
START_GRACE_S = 30  # a command without a pid file after this long never started
OWN_VARS = ("KOI_ENV", "KOI_SHA", "KOI_TAG")

_ONCE = "bash -c {command}\ncode=$?\n"
_REPEAT = """end=$((SECONDS + {wait_s}))
while :; do
  bash -c {command}
  code=$?
  left=$((end - SECONDS))
  if [ $code -eq 0 ] || [ $left -le 0 ]; then break; fi
  sleep $((left < {every} ? left : {every}))
done
"""


def host_env(also_without: Iterable[str] = ()) -> dict[str, str]:
    """The host's environment without koi's secrets, a deploy's variables and the names in `also_without`."""
    drop = {*SECRET_NAMES, *OWN_VARS, *also_without}
    return {k: v for k, v in os.environ.items() if k not in drop}


def command_env(name: str, sha: str, tag: str = "") -> dict[str, str]:
    """`host_env` plus what is being deployed."""
    env = host_env()
    env.update(KOI_ENV=name, KOI_SHA=sha)
    if tag:
        env["KOI_TAG"] = tag
    return env


def script_path(folder: Path, step: str) -> Path:
    return folder / f"{step}.sh"


def log_path(folder: Path, step: str) -> Path:
    return folder / f"{step}.log"


def start(folder: Path, step: str, command: str, cwd: Path, env: dict[str, str], repeat_s: int | None = None) -> None:
    """Start `command` detached. With `repeat_s` it is repeated until it exits 0 or that many seconds passed."""
    folder.mkdir(parents=True, exist_ok=True)
    quoted = shlex.quote(command)
    body = _ONCE.format(command=quoted) if repeat_s is None else \
        _REPEAT.format(command=quoted, wait_s=int(repeat_s), every=HEALTH_EVERY_S)
    base = folder / step
    pid, tmp, done = (shlex.quote(f"{base}{ext}") for ext in (".pid", ".exit.tmp", ".exit"))
    script = script_path(folder, step)
    script.write_text(f"# written by koi\necho $$ > {pid}\n{body}echo $code > {tmp} && mv {tmp} {done}\n",
                      encoding="utf-8")
    with open(log_path(folder, step), "ab") as log:
        # `bash -c`, not a login shell: a profile could bring back the secrets removed from `env`
        subprocess.Popen(["bash", str(script)], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True)


def _number(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def exit_code(folder: Path, step: str) -> int | None:
    return _number(folder / f"{step}.exit")


def pid(folder: Path, step: str) -> int | None:
    n = _number(folder / f"{step}.pid")
    return n if n and n > 1 else None


def _reap(n: int) -> None:
    try:
        os.waitpid(n, os.WNOHANG)  # our child, also after koi's self-restart (which keeps the pid)
    except OSError:
        pass


def _cmdline(n: int) -> str:
    try:
        return Path(f"/proc/{n}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        pass
    try:  # macOS has no /proc
        return subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(n)], capture_output=True, text=True,
                              timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _is_ours(n: int, folder: Path, step: str) -> bool:
    """Is the process alive and really ours? A pid reused after a reboot has another command line."""
    _reap(n)
    return str(script_path(folder, step)) in _cmdline(n)


def running(folder: Path, step: str) -> bool:
    n = pid(folder, step)
    return n is not None and _is_ours(n, folder, step)


class Look(NamedTuple):
    """What one look at a started command says."""
    state: str  # "starting" (no pid yet), "running", "ended" (see `code`) or "gone" (killed, or never started)
    code: int | None = None


def look(folder: Path, step: str, elapsed_s: float) -> Look:
    """The one answer to what a command does, `elapsed_s` seconds after its start.

    The script writes its files while koi looks, so the pid is read once and everything is decided from that value:
    read twice, a command that writes its pid in between looks like one that was killed (T-521).
    """
    code = exit_code(folder, step)
    if code is not None:
        return Look("ended", code)
    n = pid(folder, step)
    if n is not None and _is_ours(n, folder, step):
        return Look("running")
    code = exit_code(folder, step)  # it may have ended since the first look
    if code is not None:
        return Look("ended", code)
    return Look("starting" if n is None and elapsed_s < START_GRACE_S else "gone")


def _group_gone(n: int, wait_s: float) -> bool:
    end = time.monotonic() + wait_s
    while True:
        _reap(n)
        try:
            os.killpg(n, 0)
        except (ProcessLookupError, PermissionError):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


def stop(folder: Path, step: str) -> None:
    """End the command and everything it started; nothing when the process is not (or no longer) ours."""
    n = pid(folder, step)
    if n is None or not _is_ours(n, folder, step):
        return
    for sig, wait_s in ((signal.SIGTERM, STOP_WAIT_S), (signal.SIGKILL, 1.0)):
        try:
            os.killpg(n, sig)
        except (ProcessLookupError, PermissionError):
            return
        if _group_gone(n, wait_s):
            return


def output_tail(folder: Path, step: str, secrets: tuple[str, ...] = (), lines: int = 15, chars: int = 1500) -> str:
    """The last lines of the output, without secret values."""
    try:
        with open(log_path(folder, step), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            text = f.read().decode(errors="replace")
    except OSError:
        return ""
    return "\n".join(redact(text, secrets).strip().splitlines()[-lines:])[-chars:]


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Hide the values of koi's secrets: from the environment and the given ones (a project's own)."""
    values = {v for v in (*(os.environ.get(k) for k in SECRET_NAMES), *secrets) if v and len(v) >= 4}
    for value in sorted(values, key=len, reverse=True):
        text = text.replace(value, "***")
    return text
