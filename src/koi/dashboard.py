"""Run the dashboard in Docker: `koi dash` (also started by `koi up` when enabled in ~/.koi/config/koi.yaml)."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from koi import __version__, config as config_mod, lan, paths, times
from koi.kai import RUN_DIR, RUN_VOLUME

CONTAINER = "koi-dash"
PACKAGE = Path(__file__).resolve().parent
VERSION_FILE = "_version.txt"  # written into the image: it has no pyproject and no install metadata

DOCKERFILE = """\
FROM python:3.12-slim
RUN pip install --no-cache-dir "PyYAML>=6"
COPY koi /app/koi
RUN mkdir -p /run/koi-kai && chmod 1777 /run/koi-kai
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
LABEL koi.code="{code}"
EXPOSE 7777
CMD ["python", "-m", "koi", "dash", "--serve", "--host", "0.0.0.0", "--port", "7777"]
"""


def code_hash() -> str:
    h = hashlib.sha256()
    h.update(f"version={__version__}".encode())
    for path in sorted(PACKAGE.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in (
                ".py", ".html", ".svg", ".md", ".js", ".css", ".woff2", ".sh"):
            h.update(str(path.relative_to(PACKAGE)).encode())
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


def _docker(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def image_code(image: str) -> str | None:
    p = _docker("image", "inspect", "-f", '{{ index .Config.Labels "koi.code" }}', image)
    return p.stdout.strip() if p.returncode == 0 else None


def build(image: str) -> None:
    code = code_hash()
    with tempfile.TemporaryDirectory(prefix="koi-dash-") as tmp:
        shutil.copytree(PACKAGE, Path(tmp) / "koi", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", VERSION_FILE))
        (Path(tmp) / "koi" / VERSION_FILE).write_text(__version__, encoding="utf-8")
        (Path(tmp) / "Dockerfile").write_text(DOCKERFILE.format(code=code))
        p = subprocess.run(["docker", "build", "-q", "-t", image, tmp], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"docker build failed: {p.stderr.strip()[-500:]}")


LAN_INNER_PORT = 7778


def container_info() -> tuple[str, str] | None:
    """(koi.code, koi.lan) labels of the running dashboard container, else None."""
    p = _docker("inspect", "-f",
                '{{.State.Running}}|{{ index .Config.Labels "koi.code" }}|{{ index .Config.Labels "koi.lan" }}', CONTAINER)
    if p.returncode != 0:
        return None
    running, _, rest = p.stdout.strip().partition("|")
    code, _, lan_label_ = rest.partition("|")
    return (code, lan_label_) if running == "true" else None


def restart_policy() -> str | None:
    """Docker restart policy of the dashboard container (`no`, `unless-stopped`, ...), None if unknown."""
    p = _docker("inspect", "-f", "{{.HostConfig.RestartPolicy.Name}}", CONTAINER)
    return p.stdout.strip() if p.returncode == 0 else None


def _drop_restart_policy() -> None:
    """Containers made before the dashboard followed koi use `unless-stopped` and start at every boot.
    Switch them to `no` in place; a failure is not fatal (koi still works, the container may restart at boot)."""
    policy = restart_policy()
    if policy and policy != "no":
        _docker("update", "--restart", "no", CONTAINER)


def container_code() -> str | None:
    info = container_info()
    return info[0] if info else None


def lan_addresses(gcfg) -> list[str]:
    """Private addresses to publish on when the LAN is on; clear error when there are none."""
    try:
        addrs = lan.bind_addresses(gcfg)
    except ValueError as e:
        raise RuntimeError(str(e)) from e
    if not addrs:
        raise RuntimeError("dashboard_lan is on but no private network address was found "
                           "(set `dashboard_lan_bind` to your 192.168.x.x / 10.x.x.x address, or turn the LAN off "
                           "with `koi dash --no-lan`)")
    return addrs


def lan_label(gcfg, addrs: list[str] | None) -> str:
    """Value of the `koi.lan` label: `off`, or the exact LAN configuration (changing it recreates the container)."""
    if not addrs:
        return "off"
    hosts = ",".join(sorted(lan.allowed_hosts(gcfg, addrs, gcfg.dashboard_port)))
    return f"on;{gcfg.dashboard_port};{','.join(addrs)};{hosts};{gcfg.dashboard_device_days}"


def run_args(gcfg, code: str, home: str, addrs: list[str] | None, uid: int | None = None, gid: int | None = None,
             tz: str | None = None, host_home: str | None = None) -> list[str]:
    """`docker run` arguments (pure). The local port is published on 127.0.0.1 only; LAN ports only on the
    given private addresses, never 0.0.0.0. `tz` (the host's timezone name) becomes the container's `TZ`.
    `host_home` becomes its `HOME`, so `~` and the secret folders (`~/.ssh`, ...) mean the same as on the host."""
    uid = os.getuid() if uid is None else uid
    gid = os.getgid() if gid is None else gid
    args = ["run", "-d", "--name", CONTAINER, "--restart", "no", "--user", f"{uid}:{gid}",
            "-p", f"127.0.0.1:{gcfg.dashboard_port}:7777"]  # localhost only
    for a in addrs or []:
        if not lan.is_private(a):
            raise ValueError(f"refusing to publish on non-private address {a}")
        shown = f"[{a}]" if ":" in a else a
        args += ["-p", f"{shown}:{gcfg.dashboard_port}:{LAN_INNER_PORT}"]
    if addrs:
        hosts = ",".join(sorted(lan.allowed_hosts(gcfg, addrs, gcfg.dashboard_port)))
        args += ["-e", f"KOI_LAN_PORT={LAN_INNER_PORT}", "-e", f"KOI_LAN_HOSTS={hosts}",
                 "-e", f"KOI_DEVICE_DAYS={gcfg.dashboard_device_days}"]
    args += ["-e", f"{lan.PUBLISHED_ENV}={','.join(addrs or [])}"]  # the address phones use, in order of preference
    if tz:
        args += ["-e", f"TZ={tz}"]
    if host_home:
        args += ["-e", f"HOME={host_home}"]
    args += ["-v", f"{RUN_VOLUME}:{RUN_DIR}"]  # shared with koi-kai: its terminal socket, no network port
    args += ["-v", f"{home}:{home}", "-e", f"KOI_HOME={home}", "--label", f"koi.code={code}",
             "--label", f"koi.lan={lan_label(gcfg, addrs)}", gcfg.dashboard_image]
    return args


def lan_urls(gcfg, addrs: list[str]) -> list[str]:
    return [f"http://{lan._hostport(a, gcfg.dashboard_port)}" for a in addrs]


def ensure(gcfg: config_mod.GlobalConfig | None = None) -> str:
    """Make sure the dashboard container runs the current code and LAN setting. Returns its URL."""
    gcfg = gcfg or config_mod.load_global()
    code = code_hash()
    url = f"http://localhost:{gcfg.dashboard_port}"
    addrs = lan_addresses(gcfg) if gcfg.dashboard_lan else None
    want = (code, lan_label(gcfg, addrs))
    if container_info() == want:
        _drop_restart_policy()
        return url
    if image_code(gcfg.dashboard_image) != code:
        build(gcfg.dashboard_image)
    home = str(paths.home())
    _docker("rm", "-f", CONTAINER)
    p = _docker(*run_args(gcfg, code, home, addrs, tz=times.host_tz(), host_home=str(Path.home())))
    if p.returncode != 0:
        if container_info() == want:  # someone else started the same version at the same moment
            return url
        raise RuntimeError(f"could not start the dashboard: {p.stderr.strip()[-500:]}")
    return url


def stop() -> bool:
    return _docker("rm", "-f", CONTAINER).returncode == 0
