"""Run the dashboard in Docker: `koi dash` (also started by `koi up` when enabled in ~/.koi/config/koi.yaml)."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from koi import config as config_mod, paths

CONTAINER = "koi-dash"
PACKAGE = Path(__file__).resolve().parent

DOCKERFILE = """\
FROM python:3.12-slim
RUN pip install --no-cache-dir "PyYAML>=6"
COPY koi /app/koi
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
LABEL koi.code="{code}"
EXPOSE 7777
CMD ["python", "-m", "koi", "dash", "--serve", "--host", "0.0.0.0", "--port", "7777"]
"""


def code_hash() -> str:
    h = hashlib.sha256()
    for path in sorted(PACKAGE.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in (".py", ".html", ".svg", ".md"):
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
        shutil.copytree(PACKAGE, Path(tmp) / "koi", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (Path(tmp) / "Dockerfile").write_text(DOCKERFILE.format(code=code))
        p = subprocess.run(["docker", "build", "-q", "-t", image, tmp], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"docker build failed: {p.stderr.strip()[-500:]}")


def container_code() -> str | None:
    p = _docker("inspect", "-f", '{{.State.Running}} {{ index .Config.Labels "koi.code" }}', CONTAINER)
    if p.returncode != 0:
        return None
    running, _, code = p.stdout.strip().partition(" ")
    return code if running == "true" else None


def ensure(gcfg: config_mod.GlobalConfig | None = None) -> str:
    """Make sure the dashboard container runs the current code. Returns its URL."""
    gcfg = gcfg or config_mod.load_global()
    code = code_hash()
    url = f"http://localhost:{gcfg.dashboard_port}"
    if container_code() == code:
        return url
    if image_code(gcfg.dashboard_image) != code:
        build(gcfg.dashboard_image)
    home = str(paths.home())
    _docker("rm", "-f", CONTAINER)
    p = _docker("run", "-d", "--name", CONTAINER, "--restart", "unless-stopped",
                "--user", f"{os.getuid()}:{os.getgid()}",
                "-p", f"127.0.0.1:{gcfg.dashboard_port}:7777",  # localhost only
                "-v", f"{home}:{home}", "-e", f"KOI_HOME={home}", "--label", f"koi.code={code}",
                gcfg.dashboard_image)
    if p.returncode != 0:
        if container_code() == code:  # someone else started the same version at the same moment
            return url
        raise RuntimeError(f"could not start the dashboard: {p.stderr.strip()[-500:]}")
    return url


def stop() -> bool:
    return _docker("rm", "-f", CONTAINER).returncode == 0
