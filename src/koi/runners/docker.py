"""DockerRunner: one container per run, using the docker CLI (no extra Python dependencies)."""

from __future__ import annotations

import hashlib
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from koi import ci_parity, container_limits, package_cache, runner_health
from koi import mounts as data_mounts
from koi.config import RunnerConfig
from koi.local_ai import HOST_ALIAS
from koi.runners import OUTPUT_TAIL, OUTPUT_TEXT, RunSpec, RunState, containers, read_exit_code, write_script

ROOT = "/work"
KOI_SRC = "/opt/koi-src"


def _container_command(command: str) -> tuple[str, list[str]]:
    """`koi run ci-check [args]` -> `python3 -m koi.ci_parity [args]` plus docker args that mount the installed koi
    package read-only and put it on PYTHONPATH (the agent image has no `koi`). Other commands pass unchanged."""
    module = ci_parity.module_command(command)
    if module is None:
        return command, []
    import koi

    pkg = Path(koi.__file__).resolve().parent
    return (module,
            ["-v", f"{pkg}:{KOI_SRC}/koi:ro", "-e", f"PYTHONPATH={KOI_SRC}", *_cache_args()])


CACHE = "/koi-cache"
PACKAGES = "/koi-packages"  # an agent run's package cache


def _cache_args() -> list[str]:
    """A host folder kept between `koi run ci-check` runs for downloads only: CI pythons fetched by uv and pip's wheel cache.
    Each check still builds fresh venvs in a fresh clone; without it every check downloaded them again."""
    from koi import paths

    try:
        host = paths.state_dir() / "cache" / "ci"
        host.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    return ["-v", f"{host}:{CACHE}", "-e", f"UV_CACHE_DIR={CACHE}/uv", "-e", f"UV_PYTHON_INSTALL_DIR={CACHE}/python",
            "-e", f"PIP_CACHE_DIR={CACHE}/pip"]


def _data_args(spec: RunSpec) -> list[str]:
    """`-v` args for the run's data mounts. Mountpoints are made here so Docker doesn't (as root)."""
    args: list[str] = []
    for host, path, read_only in spec.mounts:
        why = data_mounts.is_secret(host)  # again, whatever validation upstream did
        if why:
            print(f"koi: not mounting {host}: {why}", file=sys.stderr)
            continue
        point = spec.workdir / Path(path).relative_to(ROOT)
        try:
            point.parent.mkdir(parents=True, exist_ok=True)
            if Path(host).is_dir():
                point.mkdir(exist_ok=True)
            else:
                point.touch()
        except OSError as e:  # data never stops a run
            print(f"koi: not mounting {host}: {e}", file=sys.stderr)
            continue
        args += ["-v", f"{host}:{path}" + (":ro" if read_only else "")]
    return args


class DockerRunner:
    kind = "docker"

    def __init__(self, cfg: RunnerConfig, project: str = ""):
        self.cfg = cfg
        self.owner = containers.owner(project)  # in every name and label: ticket and run ids repeat between projects
        self._stopping = False

    def reconfigure(self, cfg: RunnerConfig) -> None:
        """The settings changed while koi runs: the next container gets the new limits and image."""
        self.cfg = cfg

    def agent_root(self, spec: RunSpec) -> str:
        return ROOT

    def start(self, spec: RunSpec) -> str:
        cfg = self.cfg  # one reading: a reload must not mix two sets of limits into one run
        write_script(spec, ROOT, start_app=True, prelude=container_limits.exports(cfg.cpus))
        job = containers.run_job(spec.run_id)
        name = containers.container_name(containers.RUN_PREFIX, self.owner, str(spec.run_id))
        mounts: list[str] = []
        for host, rel in spec.auth_files:  # the tool's own login file, read-only; parent made here so Docker doesn't (as root)
            (spec.workdir / "home" / rel).parent.mkdir(parents=True, exist_ok=True)
            mounts += ["-v", f"{host}:{ROOT}/home/{rel}:ro"]
        mounts += _data_args(spec)
        args = [
            "--label", containers.RUN_LABEL, "--label", f"koi.ticket={spec.ticket_id}",
            *containers.labels(self.owner, job),
            "--user", f"{os.getuid()}:{os.getgid()}",
            "-v", f"{spec.workdir}:{ROOT}",
            "-w", f"{ROOT}/repo",
            "-e", f"HOME={ROOT}/home",
            "--cpus", cfg.cpus, "--memory", cfg.memory,
            "--add-host", f"{HOST_ALIAS}:host-gateway",  # Docker Desktop has the name already, Linux does not
        ]
        args += mounts
        if spec.package_cache:
            args += ["-v", f"{spec.package_cache}:{PACKAGES}"]
            for key, value in package_cache.env(PACKAGES).items():
                args += ["-e", f"{key}={value}"]
        for key, value in spec.env.items():
            args += ["-e", f"{key}={value}"]
        for key in spec.secret_env:
            if os.environ.get(key):
                args += ["-e", key]  # value comes from our environment, never on the command line
        args += [cfg.image, "bash", f"{ROOT}/ctx/run.sh"]
        proc = subprocess.run(["docker", "run", "-d", "--name", name, *args], capture_output=True, text=True)
        if proc.returncode != 0 and runner_health.is_name_conflict(proc.stderr):  # not ours to kill: it may be running
            containers.remove_leftover_run(self.owner, job)
            name = containers.fresh(name)
            proc = subprocess.run(["docker", "run", "-d", "--name", name, *args], capture_output=True, text=True)
        if proc.returncode != 0:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True)  # a failed start leaves `Created`
            problem = runner_health.classify(proc.stderr)
            if problem:
                raise runner_health.InfraError(problem, f"docker run failed: {proc.stderr.strip()}")
            raise RuntimeError(f"docker run failed: {proc.stderr.strip()}")
        return name

    def poll(self, handle: str, spec_workdir: Path) -> RunState:
        proc = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", handle],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:  # container gone: rely on the exit code file
            return RunState(False, read_exit_code(spec_workdir))
        running, code = proc.stdout.split()
        if running == "true":
            return RunState(True)
        return RunState(False, read_exit_code(spec_workdir) if read_exit_code(spec_workdir) is not None else int(code))

    def stop(self, handle: str) -> None:
        subprocess.run(["docker", "stop", "-t", "30", handle], capture_output=True)

    def cleanup(self, handle: str) -> None:
        subprocess.run(["docker", "rm", "-f", handle], capture_output=True)

    def remove_run(self, run_id: int) -> list[str]:
        """Remove the agent of a run whose handle koi could not save (`koi.run_recovery`), found by its labels."""
        return containers.remove_run(self.owner, containers.run_job(run_id))

    def stop_command(self, name: str) -> None:
        """Kill the container of a `run_command(..., name=name)` job running in this process."""
        for container in containers.active(self.owner, name):
            containers.remove(container)

    def stop_commands(self, wait_s: float = 10.0) -> None:
        """koi stops or restarts: kill every command container of this project and start no new one. Repeats until
        the commands returned, because `docker run` may not have created its container yet."""
        self._stopping = True
        end = time.monotonic() + wait_s
        while (names := containers.active(self.owner)) and time.monotonic() < end:
            for container in names:
                containers.remove(container)
            time.sleep(0.1)

    def run_command(self, repo: Path, command: str, timeout_s: int, name: str | None = None,
                    cpus: str | None = None, keep: int = OUTPUT_TAIL) -> tuple[int, str]:
        """Run a shell command (e.g. the test suite) in a throwaway agent container. No credentials.
        `name` is the job (so `stop_command(name)` can kill it); what an earlier koi process left of it is removed."""
        job = name or f"cmd-{os.getpid()}-{secrets.token_hex(4)}"
        command, extra = _container_command(command)
        cfg = self.cfg  # commands run on worker threads, beside a reload
        cpus = cpus or cfg.cpus
        args = [*containers.labels(self.owner, job), "--user", f"{os.getuid()}:{os.getgid()}",
                "-v", f"{repo}:{ROOT}/repo", "-w", f"{ROOT}/repo", "-e", "HOME=/tmp", *extra,
                "--cpus", cpus, "--memory", cfg.memory, cfg.image, "bash", "-lc",
                container_limits.exports(cpus) + command]
        if name:
            containers.remove_leftover_commands(self.owner, job)
        container = containers.container_name("koi-verify-", self.owner, job)
        code, output, conflict = self._run_container(container, job, args, timeout_s, keep)
        if conflict:  # Docker works, only the name is taken: clear our leftover and try once more under a free name
            containers.remove_leftover_commands(self.owner, job)
            code, output, _ = self._run_container(containers.fresh(container), job, args, timeout_s, keep)
        return code, output

    def _run_container(self, container: str, job: str, args: list[str], timeout_s: int,
                       keep: int = OUTPUT_TAIL) -> tuple[int, str, bool]:
        """(exit code, output, name conflict) of one `docker run --rm`."""
        container = containers.claim(container, self.owner, job)
        try:
            if self._stopping:  # after the claim, so `stop_commands` sees every command that gets past this
                return 137, "koi is stopping", False
            proc = subprocess.run(["docker", "run", "--rm", "--name", container, *args],
                                  capture_output=True, timeout=timeout_s, **OUTPUT_TEXT)
            conflict = proc.returncode == 125 and runner_health.is_name_conflict(proc.stderr)
            return proc.returncode, (proc.stdout + proc.stderr)[-keep:], conflict
        except subprocess.TimeoutExpired:
            containers.remove(container)
            return 124, f"timed out after {timeout_s}s", False
        finally:
            containers.release(container)


def image_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "agent_image"


def agent_image_hash() -> str:
    """Hash of the files in agent_image/: the image's `koi.code` label (`koi update` rebuilds when it differs)."""
    h = hashlib.sha256()
    root = image_dir()
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            h.update(str(path.relative_to(root)).encode())
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


IMAGE_TOOLS = ("claude", "codex", "copilot", "gemini")  # agent CLIs the Dockerfile can install (`KOI_TOOLS`)


def parse_tools(value: str | list[str] | None) -> list[str] | None:
    """`--tools claude,codex` -> ["claude", "codex"]; None/empty = the Dockerfile default (claude only).
    Raises ValueError for a tool the image cannot install."""
    if value is None:
        return None
    items = value.split(",") if isinstance(value, str) else list(value)
    tools = [t.strip() for t in items if t and t.strip()]
    bad = [t for t in tools if t not in IMAGE_TOOLS]
    if bad:
        raise ValueError(f"unknown image tool {bad[0]!r} (use {', '.join(IMAGE_TOOLS)})")
    return list(dict.fromkeys(tools)) or None


def build_command(tag: str, browser: bool = True, tools: list[str] | None = None,
                  versions: dict[str, str] | None = None) -> list[str]:
    """The `docker build` argv. Without `tools` it is exactly the old command (Dockerfile default: claude).
    `versions` ({tool: version}) replaces the Dockerfile's pins, see `koi.tool_versions`."""
    cmd = ["docker", "build", "--label", f"koi.code={agent_image_hash()}",
           "--label", f"koi.browser={1 if browser else 0}",
           "--build-arg", f"KOI_BROWSER={1 if browser else 0}"]
    if tools:  # the label lets `koi update` rebuild with the same tools
        cmd += ["--build-arg", f"KOI_TOOLS={','.join(tools)}", "--label", f"koi.tools={','.join(tools)}"]
    if versions:
        from koi import tool_versions

        cmd += tool_versions.build_args(versions)
    return cmd + ["-t", tag, str(image_dir())]


def build_image(tag: str, browser: bool = True, tools: list[str] | None = None,
                versions: dict[str, str] | None = None) -> int:
    return subprocess.call(build_command(tag, browser, tools, versions))
