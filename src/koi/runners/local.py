"""LocalRunner: runs the agent tool directly on this machine, in the run's own git checkout.

Less isolated than Docker: the agent's Bash runs as you. Tool allowlists still apply.
Like Docker, the agent gets an empty HOME (the run's home/ dir), so your own ~/.claude (CLAUDE.md,
agents, skills, hooks, MCP) never applies. Credentials come from the secrets files (spec.secret_env: CLAUDE_CODE_OAUTH_TOKEN,
ANTHROPIC_API_KEY, OPENAI_API_KEY, COPILOT_GITHUB_TOKEN, GEMINI_API_KEY or KOI_LOCAL_API_KEY) or a login file symlinked into
home/ (spec.auth_files).
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from koi import ci_parity, mounts as data_mounts, package_cache
from koi.config_secrets import SECRET_NAMES
from koi.executors import credentials
from koi.runners import OUTPUT_TAIL, OUTPUT_TEXT, RunSpec, RunState, read_exit_code, write_script


def _local_command(command: str) -> str:
    """`koi run ci-check [args]` runs as `<this python> -P -m koi.ci_parity [args]`: the code of the running koi, whatever
    `koi` is on PATH. -P: files of the repository (`json.py`) must not hide Python's own."""
    return ci_parity.module_command(command, f"{shlex.quote(sys.executable)} -P") or command


class LocalRunner:
    kind = "local"

    # Class-level so runners built without __init__ (tests) still work.
    _cmd_procs: dict[str, subprocess.Popen] = {}
    _cmd_lock = threading.Lock()
    _stopping = False

    def __init__(self):
        self._cmd_procs = {}  # per project: ticket ids repeat between projects

    def agent_root(self, spec: RunSpec) -> str:
        return str(spec.workdir)

    def start(self, spec: RunSpec) -> str:
        script = write_script(spec, str(spec.workdir))
        cache = package_cache.env(spec.package_cache) if spec.package_cache else {}
        env = {**os.environ, **cache, **spec.env}
        for key in SECRET_NAMES:
            if key not in spec.secret_env:
                env.pop(key, None)
        for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                    *credentials.host_settings(spec.tool)):
            env.pop(key, None)
        home = spec.workdir / "home"
        home.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(home)
        for host, rel in spec.auth_files:  # symlink the tool's login file: no copy of the secret into the run dir
            link = home / rel
            link.parent.mkdir(parents=True, exist_ok=True)
            link.unlink(missing_ok=True)
            link.symlink_to(host)
        self._link_data(spec)
        log = open(spec.workdir / "out" / "runner.log", "ab")
        proc = subprocess.Popen(["bash", str(script)], env=env, stdout=log, stderr=log,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        log.close()
        return f"pid:{proc.pid}"

    @staticmethod
    def _link_data(spec: RunSpec) -> None:
        """Data mounts as symlinks to the originals (read-only cannot be enforced without a container)."""
        for host, path, _read_only in spec.mounts:
            why = data_mounts.is_secret(host)
            if why:
                print(f"koi: not linking {host}: {why}", file=sys.stderr)
                continue
            link = Path(path)
            try:
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(host)
            except OSError as e:  # data never stops a run
                print(f"koi: not linking {host}: {e}", file=sys.stderr)

    @staticmethod
    def _pid(handle: str) -> int:
        return int(handle.split(":", 1)[1])

    @staticmethod
    def _cmdline(pid: int) -> str | None:
        try:
            return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            return None

    def _is_ours(self, pid: int) -> bool:
        cmd = self._cmdline(pid)
        return cmd is None or "run.sh" in cmd

    def poll(self, handle: str, spec_workdir: Path) -> RunState:
        pid = self._pid(handle)
        try:
            done_pid, status = os.waitpid(pid, os.WNOHANG)  # reap if it is our child
            if done_pid == 0:
                return RunState(True)
        except ChildProcessError:  # not our child (coordinator restarted): check it is alive
            try:
                os.kill(pid, 0)
                if not self._is_ours(pid):  # pid reused by an unrelated process after a reboot
                    return RunState(False, read_exit_code(spec_workdir))
                code = read_exit_code(spec_workdir)
                return RunState(code is None, code)
            except ProcessLookupError:
                pass
        return RunState(False, read_exit_code(spec_workdir))

    def stop(self, handle: str) -> None:
        try:
            os.killpg(self._pid(handle), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass

    def cleanup(self, handle: str) -> None:
        pass

    def stop_command(self, name: str) -> None:
        """Kill the process group of a `run_command(..., name=name)` job."""
        with self._cmd_lock:
            proc = self._cmd_procs.get(name)
        if proc is not None:
            self._kill_group(proc)

    @staticmethod
    def _kill_group(proc: subprocess.Popen) -> None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def stop_commands(self, wait_s: float = 10.0) -> None:
        """koi stops or restarts: kill every command of this project, start no new one and wait until they returned."""
        with self._cmd_lock:
            self._stopping = True
            procs = list(self._cmd_procs.values())
        for proc in procs:
            self._kill_group(proc)
        end = time.monotonic() + wait_s
        while self._cmd_procs and time.monotonic() < end:
            time.sleep(0.02)

    def run_command(self, repo: Path, command: str, timeout_s: int, name: str | None = None,
                    cpus: str | None = None, keep: int = OUTPUT_TAIL) -> tuple[int, str]:
        env = {k: v for k, v in os.environ.items()
               if k not in SECRET_NAMES}
        with self._cmd_lock:
            if self._stopping:
                return 137, "koi is stopping"
            proc = subprocess.Popen(["bash", "-lc", _local_command(command)], cwd=repo, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                    **OUTPUT_TEXT)
            key = name or f"anon-{proc.pid}"
            self._cmd_procs[key] = proc
        try:
            out, _ = proc.communicate(timeout=timeout_s)
            return proc.returncode, (out or "")[-keep:]
        except subprocess.TimeoutExpired:
            self._kill_group(proc)
            proc.communicate()
            return 124, f"timed out after {timeout_s}s"
        finally:
            with self._cmd_lock:
                self._cmd_procs.pop(key, None)
