"""The containers and the agent image of one project, for `koi delete project`. Never the shared agent image."""
from __future__ import annotations

import shutil
import subprocess

from koi import config as config_mod, project_image
from koi.runners import containers


def _docker(*args: str, run=None) -> subprocess.CompletedProcess | None:
    run = run or subprocess.run
    try:
        return run(["docker", *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None


def available() -> bool:
    return shutil.which("docker") is not None


def container_names(name: str) -> list[str] | None:
    """The containers koi started for this project on this install; None when Docker does not answer."""
    proc = _docker("ps", "-a", "--filter", f"label=koi.owner={containers.owner(name)}", "--format", "{{.Names}}")
    return proc.stdout.split() if proc and proc.returncode == 0 else None


def own_image(name: str) -> str | None:
    """The tag of the image made for this project alone; None without one or when another project uses it."""
    image = project_image.tag(name)
    proc = _docker("image", "inspect", "--format", f'{{{{index .Config.Labels "{project_image.PROJECT}"}}}}', image)
    if not proc or proc.returncode != 0 or proc.stdout.strip() != name or image == project_image.SHARED:
        return None
    for other in config_mod.projects():
        if other == name:
            continue
        try:
            if config_mod.load(other, with_secrets=False).runner.image == image:
                return None
        except Exception:  # noqa: BLE001 - a broken project may use it: keep it
            return None
    return image


def remove_containers(name: str) -> str | None:
    """Stop and remove them; what to tell the person when that did not work."""
    names = container_names(name)
    if names is None:
        return "Docker did not answer, so containers or the image of the project may be left (docker ps -a, docker images)"
    left = [n for n in names if (p := _docker("rm", "-f", n)) is None or p.returncode != 0]
    return f"could not remove: {', '.join(left)} (docker rm -f)" if left else None


def remove_image(image: str) -> str | None:
    proc = _docker("rmi", image)
    return None if proc and proc.returncode == 0 else f"could not remove the image (docker rmi {image})"
