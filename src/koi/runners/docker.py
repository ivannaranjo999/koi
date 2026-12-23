"""DockerRunner: one container per run, using the docker CLI (no extra Python dependencies)."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

from koi import mounts as data_mounts, runner_health
from koi.config import RunnerConfig
from koi.runners import RunSpec, RunState, read_exit_code, write_script

ROOT = "/work"
KOI_SRC = "/opt/koi-src"


def _container_command(command: str) -> tuple[str, list[str]]:
    """`koi ci-check [args]` -> `python3 -m koi.ci_parity [args]` plus docker args that mount the installed koi
    package read-only and put it on PYTHONPATH (the agent image has no `koi`). Other commands pass unchanged."""
    if command.split()[:2] != ["koi", "ci-check"]:
        return command, []
    import koi

    rest = command.strip()[len("koi"):].lstrip()[len("ci-check"):]
    pkg = Path(koi.__file__).resolve().parent
    return ("python3 -m koi.ci_parity" + rest,
            ["-v", f"{pkg}:{KOI_SRC}/koi:ro", "-e", f"PYTHONPATH={KOI_SRC}", *_cache_args()])


CACHE = "/koi-cache"


def _cache_args() -> list[str]:
    """A host folder kept between full checks for downloads only: CI pythons fetched by uv and pip's wheel cache.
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

    def __init__(self, cfg: RunnerConfig):
        self.cfg = cfg

    def agent_root(self, spec: RunSpec) -> str:
        return ROOT

    @staticmethod
    def _name(spec_or_handle) -> str:
        return spec_or_handle if isinstance(spec_or_handle, str) else f"koi-run-{spec_or_handle.run_id}"

    def start(self, spec: RunSpec) -> str:
        write_script(spec, ROOT, start_app=True)
        name = self._name(spec)
        mounts: list[str] = []
        for host, rel in spec.auth_files:  # the tool's own login file, read-only; parent made here so Docker doesn't (as root)
            (spec.workdir / "home" / rel).parent.mkdir(parents=True, exist_ok=True)
            mounts += ["-v", f"{host}:{ROOT}/home/{rel}:ro"]
        mounts += _data_args(spec)
        args = [
            "docker", "run", "-d", "--name", name,
            "--label", "koi.run=1", "--label", f"koi.ticket={spec.ticket_id}",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "-v", f"{spec.workdir}:{ROOT}",
            "-w", f"{ROOT}/repo",
            "-e", f"HOME={ROOT}/home",
            "--cpus", self.cfg.cpus, "--memory", self.cfg.memory,
        ]
        args += mounts
        for key, value in spec.env.items():
            args += ["-e", f"{key}={value}"]
        for key in spec.secret_env:
            if os.environ.get(key):
                args += ["-e", key]  # value comes from our environment, never on the command line
        args += [self.cfg.image, "bash", f"{ROOT}/ctx/run.sh"]
        proc = subprocess.run(args, capture_output=True, text=True)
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

    @staticmethod
    def _command_container(name: str) -> str:
        return f"koi-verify-{name}"

    def stop_command(self, name: str) -> None:
        """Kill the container of a `run_command(..., name=name)` job."""
        subprocess.run(["docker", "rm", "-f", self._command_container(name)], capture_output=True)

    def run_command(self, repo: Path, command: str, timeout_s: int, name: str | None = None,
                    cpus: str | None = None) -> tuple[int, str]:
        """Run a shell command (e.g. the test suite) in a throwaway agent container. No credentials.
        `name` makes the container unique per job (so `stop_command(name)` can kill it)."""
        name = (self._command_container(name) if name
                else f"koi-verify-{os.getpid()}-{abs(hash(str(repo))) % 10**8}")
        command, extra = _container_command(command)
        args = ["docker", "run", "--rm", "--name", name, "--user", f"{os.getuid()}:{os.getgid()}",
                "-v", f"{repo}:{ROOT}/repo", "-w", f"{ROOT}/repo", "-e", "HOME=/tmp", *extra,
                "--cpus", cpus or self.cfg.cpus, "--memory", self.cfg.memory, self.cfg.image, "bash", "-lc", command]
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout_s)
            return proc.returncode, (proc.stdout + proc.stderr)[-6000:]
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
            return 124, f"timed out after {timeout_s}s"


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


IMAGE_TOOLS = ("claude", "codex")  # agent CLIs the Dockerfile can install (`KOI_TOOLS`)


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


def build_command(tag: str, browser: bool = True, tools: list[str] | None = None) -> list[str]:
    """The `docker build` argv. Without `tools` it is exactly the old command (Dockerfile default: claude)."""
    cmd = ["docker", "build", "--label", f"koi.code={agent_image_hash()}",
           "--label", f"koi.browser={1 if browser else 0}",
           "--build-arg", f"KOI_BROWSER={1 if browser else 0}"]
    if tools:  # the label lets `koi update` rebuild with the same tools
        cmd += ["--build-arg", f"KOI_TOOLS={','.join(tools)}", "--label", f"koi.tools={','.join(tools)}"]
    return cmd + ["-t", tag, str(image_dir())]


def build_image(tag: str, browser: bool = True, tools: list[str] | None = None) -> int:
    return subprocess.call(build_command(tag, browser, tools))
