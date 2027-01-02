"""The `koi-kai` container: Claude Code in tmux with the access `mounts.py` allows. One per koi install.

`ensure()` starts it or keeps the running one, `stop()` removes it (`koi down`). See docs/kai.md.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

from koi import __version__, image_tools, paths, times
from koi import config as config_mod, config_secrets
from koi.dashboard import VERSION_FILE
from koi.executors import credentials
from koi.kai import CONTAINER, IMAGE, mounts, RUN_DIR, RUN_VOLUME, SESSION
from koi.kai.home import ensure_home
from koi.runners import docker as docker_runner

PACKAGE = Path(__file__).resolve().parent.parent
BASE_IMAGE = config_mod.RunnerConfig().image
SRC = "/opt/koi-src"
NO_DOCKER = "kAI needs Docker, which is not installed on this machine"
IGNORED = ("__pycache__", "*.pyc", VERSION_FILE)

DOCKERFILE = f"""\
FROM {BASE_IMAGE}
RUN apt-get update \\
 && apt-get install -y --no-install-recommends tmux \\
 && rm -rf /var/lib/apt/lists/*
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8
COPY koi {SRC}/koi
COPY koi-command /usr/local/bin/koi
RUN chmod -R a+rX {SRC} && chmod 755 /usr/local/bin/koi \\
 && mkdir -p /opt/koi && ln -s {SRC}/koi/docs /opt/koi/docs \\
 && mkdir -p {RUN_DIR} && chmod 1777 {RUN_DIR}
CMD ["bash", "{SRC}/koi/kai/session.sh"]
"""
# -P: `koi` runs in ~/.koi, which kAI can write to; nothing there may be imported
KOI_COMMAND = f'#!/bin/sh\nPYTHONPATH={SRC} exec python3 -P -m koi "$@"\n'


def _docker(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, env=env)


def check_docker() -> None:
    """Raise RuntimeError when Docker is missing or does not answer."""
    try:
        p = _docker("version", "--format", "{{.Server.Version}}")
    except FileNotFoundError as e:
        raise RuntimeError(NO_DOCKER) from e
    if p.returncode != 0:
        why = (p.stderr.strip().splitlines() or ["no answer"])[-1]
        raise RuntimeError(f"kAI needs Docker, which is not running or not reachable for your user: {why}")


# ------------------------------------------------------------------ image
def _image_label(image: str, key: str) -> str | None:
    """The image's label `key`; None when the image does not exist."""
    p = _docker("image", "inspect", "-f", '{{ index .Config.Labels "%s" }}' % key, image)
    return p.stdout.strip() if p.returncode == 0 else None


def code_hash() -> str:
    """Hash of everything that goes into the image, whatever its suffix (docs/ is a link in a checkout)."""
    h = hashlib.sha256(f"version={__version__}\n{DOCKERFILE}\n{KOI_COMMAND}".encode())
    skip = shutil.ignore_patterns(*IGNORED)
    for folder, dirs, files in os.walk(PACKAGE, followlinks=True):
        ignored = skip(folder, dirs + files)
        dirs[:] = sorted(d for d in dirs if d not in ignored)
        for name in sorted(f for f in files if f not in ignored):
            path = Path(folder) / name
            h.update(f"\n{path.relative_to(PACKAGE)}\n".encode())
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


def _ensure_base() -> None:
    """The agent image, built when missing. It must have Claude Code (an image can be built without)."""
    if _image_label(BASE_IMAGE, "koi.tools") is None:
        tools = image_tools.configured_tools()  # always has claude when there is no image yet
        if docker_runner.build_image(BASE_IMAGE, tools=None if tools == ["claude"] else tools) != 0:
            raise RuntimeError(f"could not build {BASE_IMAGE} (run `koi run image` to see why)")
    if image_tools.missing_tools(_image_label(BASE_IMAGE, "koi.tools"), ["claude"]):
        raise RuntimeError(f"{BASE_IMAGE} has no Claude Code, which kAI needs: "
                           "run `koi run image --tools claude,codex`")


def write_context(folder: Path) -> None:
    """The build context: Dockerfile, the koi package with its version, the `koi` command."""
    shutil.copytree(PACKAGE, folder / "koi", ignore=shutil.ignore_patterns(*IGNORED))
    (folder / "koi" / VERSION_FILE).write_text(__version__, encoding="utf-8")
    (folder / "koi-command").write_text(KOI_COMMAND)
    (folder / "Dockerfile").write_text(DOCKERFILE)


def build(code: str, image: str = IMAGE) -> None:
    _ensure_base()
    with tempfile.TemporaryDirectory(prefix="koi-kai-") as tmp:
        write_context(Path(tmp))
        p = _docker("build", "-q", "--label", f"koi.code={code}", "-t", image, tmp)
    if p.returncode != 0:
        raise RuntimeError(f"docker build of {image} failed: {p.stderr.strip()[-500:]}")


# -------------------------------------------------------------- container
def credential(gcfg: config_mod.GlobalConfig) -> tuple[str, str] | None:
    """(name, value) of the Claude secret for the machine-wide billing mode. The value goes only into the
    environment of the docker call. Project secrets do not count: kAI serves every project. None on a subscription
    without a token: Claude Code then asks the human to log in, and keeps that login in kAI's home."""
    billing = gcfg.defaults.get("billing")
    mode = billing.get("mode") if isinstance(billing, dict) else None
    name = credentials.secret_env("claude", mode or config_mod.BillingConfig().mode)[0]
    value = config_secrets._real_env(name) or config_secrets.read_dotenv(paths.secrets_env()).get(name)
    if not value and name == "CLAUDE_CODE_OAUTH_TOKEN":
        return None
    if not value:
        raise RuntimeError(f"kAI needs an API key: set {name} in {paths.secrets_env()} (config/secrets.env)")
    return name, value


def run_args(plan: mounts.Plan, code: str, home: str, secret: str | None, model: str, uid: int, gid: int,
             tz: str | None = None, image: str = IMAGE) -> list[str]:
    """`docker run` arguments (pure). `secret` is a name: docker copies the value from its own environment;
    None = kAI logs in by itself."""
    args = ["run", "-d", "--init", "--name", CONTAINER, "--restart", "no", "--user", f"{uid}:{gid}",
            "--security-opt", "no-new-privileges", "-w", home,
            "-e", f"KOI_HOME={home}", "-e", f"HOME={home}/kai", "-e", "KOI_KAI=1", "-e", f"KOI_KAI_MODEL={model}"]
    if secret:
        args += ["-e", secret]
    if tz:
        args += ["-e", f"TZ={tz}"]
    for m in plan.mounts:
        args += ["-v", m.arg()]
    args += ["-v", f"{RUN_VOLUME}:{RUN_DIR}"]
    setup = hashlib.sha256(json.dumps([args, plan.identity()]).encode()).hexdigest()[:16]
    return [*args, "--label", f"koi.code={code}", "--label", f"koi.setup={setup}", image]


def container_labels() -> list[str] | None:
    """The `koi.code` and `koi.setup` labels of the running container, else None."""
    p = _docker("inspect", "-f", '{{.State.Running}}|koi.code={{ index .Config.Labels "koi.code" }}'
                                 '|koi.setup={{ index .Config.Labels "koi.setup" }}', CONTAINER)
    running, *labels = p.stdout.strip().split("|")
    return labels if p.returncode == 0 and running == "true" else None


def _labels(args: list[str]) -> list[str]:
    return [args[i + 1] for i, a in enumerate(args) if a == "--label"]


def _empty_covers() -> None:
    """What is mounted over hidden files and the backups. Made here: Docker would create a missing folder as root."""
    path = paths.kai_empty_file()
    if path.is_symlink() or (path.exists() and path.stat().st_size):
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o444)
    paths.kai_empty_dir().mkdir(exist_ok=True)
    paths.backups_dir().mkdir(mode=0o700, exist_ok=True)
    paths.removed_dir().mkdir(mode=0o700, exist_ok=True)


def ensure(gcfg: config_mod.GlobalConfig | None = None, building: Callable[[], None] = lambda: None) -> bool:
    """Make sure koi-kai runs with the current code, model and mounts. Returns whether it was (re)started.
    `building` is called before an image is built, which takes minutes."""
    gcfg = gcfg or config_mod.load_global()
    secret = credential(gcfg)
    notes = ensure_home(credential=secret is not None).warnings
    _empty_covers()
    code = code_hash()
    home = os.path.abspath(paths.home())

    def wanted() -> tuple[mounts.Plan, list[str]]:
        plan = mounts.plan()
        return plan, run_args(plan, code, home, secret and secret[0], gcfg.kai.model, os.getuid(), os.getgid(), times.host_tz())

    try:
        plan, args = wanted()
        if container_labels() == _labels(args):
            return False
        if _image_label(IMAGE, "koi.code") != code:
            building()
            build(code)
            plan, args = wanted()  # a build takes minutes: a new .env may be there by now
        for project, why in plan.skipped:
            notes.append(f"project {project}: not visible to kAI, {why}")
        for note in notes:
            print(f"kAI: {note}", file=sys.stderr)
        _docker("rm", "-f", CONTAINER)
        p = _docker(*args, env={**os.environ, **dict([secret] if secret else [])})
        if p.returncode == 0:
            return True
        if container_labels() == _labels(args):  # someone else started the same one at the same moment
            return False
    except FileNotFoundError as e:
        if e.filename == "docker":
            raise RuntimeError(NO_DOCKER) from e
        raise
    raise RuntimeError(f"could not start kAI: {p.stderr.strip()[-500:]}")


def running() -> bool | None:
    """Whether the container runs; None when there is none."""
    p = _docker("inspect", "-f", "{{.State.Running}}", CONTAINER)
    return p.stdout.strip() == "true" if p.returncode == 0 else None


def log_lines() -> list[str]:
    """The end of the container's log (the guard and session.sh; the chat itself is not in it)."""
    p = _docker("logs", "--tail", "20", CONTAINER)
    return (p.stdout + p.stderr).splitlines() if p.returncode == 0 else []


def has_session() -> bool:
    return _docker("exec", CONTAINER, "tmux", "has-session", "-t", f"={SESSION}").returncode == 0


def new_window(name: str, prompt: str) -> None:
    """Open a window in the session that starts a new chat with `prompt`; attached terminals switch to it.

    tmux runs a command given as several arguments directly, without a shell, so `prompt` is never shell text. It
    would only read a `;` at the very end as its own separator. `name` is a project name (letters, digits, `._-`)."""
    p = _docker("exec", CONTAINER, "tmux", "new-window", "-t", f"={SESSION}:", "-n", name,
                "bash", f"{SRC}/koi/kai/session.sh", "chat", prompt.rstrip("; \n") + "\n")
    if p.returncode != 0:
        raise RuntimeError(f"could not open a new chat in kAI: {p.stderr.strip()[-300:]}")


def attach() -> int:
    """Connect this terminal to the session until the user leaves it; docker's exit code."""
    return subprocess.run(["docker", "exec", "-it", CONTAINER, "tmux", "attach", "-t", SESSION]).returncode


def stop() -> bool:
    """Remove the container; True when there was one (docker prints the name of what it removed)."""
    p = _docker("rm", "-f", CONTAINER)
    return p.returncode == 0 and bool(p.stdout.strip())
