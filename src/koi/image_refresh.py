"""The `image_refresh` job: slow work on the agent image, done while koi waits for tokens. No AI.

Two steps: rebuild the image when the Dockerfile's base image has an update (same tool versions as before), and build
the next weekly `tool_update` ahead, so that after the pause only its check and the swap are left. New tool versions
are never put in use here: their check needs tokens. Runs on a worker thread, so nothing here touches the store."""
from __future__ import annotations

import datetime as dt
import json
import subprocess

from koi import agent_images, image_tools, jobs, tool_smoke, tool_update, tool_versions
from koi.runners import docker as docker_runner

PULL_MINUTES = 10
RETRY_HOURS = 6  # no network or no registry: the next pause may do better
MIN_MINUTES = 5  # less time than this left: do not begin another build


def job(engine, deadline: dt.datetime) -> str:
    return refresh(engine.cfg, deadline)


def refresh(cfg, deadline: dt.datetime | None = None, run=subprocess.run, fetch=None) -> str:
    """One line on what was done. RuntimeError: the new image was no good and the old one stays. `jobs.Later`: it could
    not be tried now."""
    if cfg.runner.kind != "docker":
        return "not using the docker runner; nothing to do"
    image, deadline = tool_update.shared_image(cfg, run), deadline or jobs.utcnow() + dt.timedelta(minutes=45)
    with tool_update.build_slot(run):
        have = tool_update.installed(image, run)
        if have is None:
            return f"{image} was not built by koi; koi never changes it"
        base = _base(cfg, image, have, deadline, run)
        ahead = _build_ahead(cfg, image, have, deadline, run, fetch or tool_versions.fetch)
        return tool_update.with_project_image(cfg, "; ".join(t for t in (base, ahead) if t), deadline, run)


# ------------------------------------------------------------------ the base image
def base_name() -> str:
    """The image the Dockerfile starts from."""
    lines = (docker_runner.image_dir() / "Dockerfile").read_text().splitlines()
    return next(line.split()[1] for line in lines if line.startswith("FROM "))


def _layers(ref: str, run) -> list[str]:
    p = run(["docker", "image", "inspect", "-f", "{{ json .RootFS.Layers }}", ref], capture_output=True, text=True)
    try:
        found = json.loads(p.stdout) if p.returncode == 0 else []
    except ValueError:
        found = []
    return found if isinstance(found, list) else []


def built_on(image_layers: list[str], base_layers: list[str]) -> bool:
    """An image begins with the layers of the base it was built from."""
    return bool(base_layers) and image_layers[:len(base_layers)] == base_layers


def _base(cfg, image: str, have: dict, deadline: dt.datetime, run) -> str:
    name = base_name()
    before = tool_update.id_and_tags(name, run)[0]
    try:
        p = run(["docker", "pull", "-q", name], capture_output=True, text=True, timeout=PULL_MINUTES * 60)
    except subprocess.TimeoutExpired:
        raise jobs.Later(f"pulling {name} took too long", RETRY_HOURS) from None
    if p.returncode != 0:
        raise jobs.Later(f"could not pull {name}: {' '.join((p.stderr or '').split())[-200:]}", RETRY_HOURS)
    base, mine = _layers(name, run), _layers(image, run)
    if not base or not mine:
        raise jobs.Later(f"could not compare {image} with {name}", RETRY_HOURS)
    if built_on(mine, base):
        return f"base {name} is current"
    agent_images._IMAGE_CACHE.pop(image, None)
    state = agent_images.image_state(image, run)
    if state["stale"] or state["missing_tools"]:  # that job also decides the tool versions
        return f"base {name} was updated; image_rebuild builds the image on it"
    try:
        tool_update.build_and_swap(cfg, image, list(have), {t: v for t, v in have.items() if v}, deadline, run, _same_tools)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"rebuild on the updated {name} took too long; old image kept") from None
    except jobs.Later:
        raise
    except RuntimeError as e:
        raise RuntimeError(f"rebuild on the updated {name}: {e}; old image kept") from None
    if before != tool_update.id_and_tags(name, run)[0]:
        tool_update.drop_untagged(before, run)
    return f"rebuilt on the updated {name}"


def _same_tools(cfg, image: str, versions: dict[str, str], run) -> str:
    """The check of an image with a new base: every tool still starts and has the version it had."""
    for tool, version in versions.items():
        got, said = tool_smoke.installed(image, tool, run)
        if got != version:
            raise RuntimeError(f"{tool} is {got or 'not working'} in the new image, not {version} ({said})")
    return "same tools"


# ------------------------------------------------------------------ the next tool update
def update_is_near(cfg) -> bool:
    """The weekly `tool_update` may change this image and is due now or within a day."""
    image = tool_update.shared_image(cfg)
    return (cfg.runner.tool_versions != "pinned" and not image_tools.pinned(image)
            and tool_update.JOB not in (cfg.jobs.disabled or []) and not tool_update.recent(tool_update.last(image)))


def _build_ahead(cfg, image: str, have: dict, deadline: dt.datetime, run, fetch) -> str:
    """Build what `tool_update` will build, under its own tag, so Docker takes every step from its cache then. A problem
    is only named: that job tries again and tells the owner."""
    left = (deadline - jobs.utcnow()).total_seconds()
    if not update_is_near(cfg) or left < MIN_MINUTES * 60:
        return ""
    try:
        target = tool_update.newest(have, fetch)
    except jobs.Later as e:
        return str(e)
    if target == have:
        return ""
    state = agent_images.image_state(image, run)
    if state["browser_unknown"]:
        return ""
    change = tool_versions.text({t: v for t, v in target.items() if v != have[t]})
    try:
        p = run(docker_runner.build_command(tool_update.build_tag(image), state["browser"], list(have), target),
                capture_output=True, text=True, timeout=left - 60)
    except subprocess.TimeoutExpired:
        return f"building {change} ahead took too long"
    return f"{change} built ahead for tool_update" if p.returncode == 0 else f"could not build {change} ahead"
