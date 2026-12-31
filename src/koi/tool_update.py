"""The weekly `tool_update` job: newest agent CLIs in the agent image, used only after a check.

Runs on a worker thread, so nothing here touches the project's store. The new image is built under its own tag and
takes over the real tag at the end: running agents keep the image they started with. The last result per image is
kept machine-wide in `paths.tool_updates_json()`, because projects share images."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from koi import agent_images, image_tools, jobs, paths, tool_smoke, tool_versions
from koi.deploy_process import redact
from koi.runners import docker as docker_runner

JOB = "tool_update"
TICKET = "TOOLS"  # pseudo ticket id of a failed update in Needs you
ACTION = "update"
RETRY_HOURS = 24  # when something outside the image (network, Docker, a usage limit) stopped the update
OTHER_PROJECT_DAYS = 6
PROJECT_MINUTES = 20  # at least, for a project's own image after the shared one: it compiles old versions
CHECK_MINUTES = 15  # of the job's time, kept for the check after the build


# ------------------------------------------------------------------ last result per image
def shared_image(cfg, run=subprocess.run) -> str:
    """The image that has the agent tools: the shared one, also when the project has its own built on it."""
    from koi import project_image

    return project_image.base_of(cfg.runner.image, run)


def _load() -> dict:
    try:
        data = json.loads(paths.tool_updates_json().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def last(image: str) -> dict:
    rec = _load().get(image)
    return rec if isinstance(rec, dict) else {}


def _store(image: str, rec: dict) -> None:
    path = paths.tool_updates_json()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**_load(), image: rec}, indent=1))
    tmp.replace(path)


def _record(cfg, versions: dict[str, str], error: str | None = None) -> None:
    _store(shared_image(cfg), {"project": cfg.name, "at": jobs.utcnow().isoformat(timespec="seconds"),
                              "versions": versions, "error": error})


# ------------------------------------------------------------------ the update
def job(engine, deadline: dt.datetime) -> str:
    return update(engine.cfg, deadline)


def update(cfg, deadline: dt.datetime | None = None, run=subprocess.run, fetch=None) -> str:
    """Bring the project's agent image up to date; returns one line. RuntimeError: the update failed and the old
    image stays. `jobs.Later`: it could not be tried now."""
    image, fetch = shared_image(cfg, run), fetch or tool_versions.fetch
    if cfg.runner.kind != "docker":
        return "not using the docker runner; nothing to do"
    if cfg.runner.tool_versions == "pinned" or image_tools.pinned(image):
        return "runner.tool_versions is pinned; nothing to do"
    with build_slot(run):
        deadline = deadline or jobs.utcnow() + dt.timedelta(minutes=45)
        return with_project_image(cfg, _update(cfg, image, deadline, run, fetch), deadline, run)


def with_project_image(cfg, done: str, deadline: dt.datetime, run) -> str:
    """After work on the shared image: the project's own image is built on it again when it changed. Inside `build_slot`."""
    from koi import project_image

    left = max(PROJECT_MINUTES * 60.0, (deadline - jobs.utcnow()).total_seconds())
    return "; ".join(t for t in (done, project_image.rebuild(cfg.runner.image, run, left)) if t)


@contextmanager
def build_slot(run) -> Iterator[None]:
    """Docker works and no other image build runs, for as long as the block takes; else `jobs.Later`."""
    if not agent_images.docker_ok(run):
        raise jobs.Later("Docker is not available", RETRY_HOURS)
    if not agent_images.BUILD_LOCK.acquire(blocking=False):  # waiting could use up the job's own time
        raise jobs.Later("another image build is running", 1)
    try:
        yield
    except OSError as e:
        raise jobs.Later(f"could not run Docker: {e}", RETRY_HOURS) from None
    finally:
        agent_images.BUILD_LOCK.release()


def installed(image: str, run) -> dict[str, str | None] | None:
    """{tool: version in the image, None = missing} for the tools it should have; None: koi did not build the image."""
    code = agent_images.image_label(image, run)
    if code is None:
        raise jobs.Later(f"{image} is not built here yet", RETRY_HOURS)
    if not code or code == "<no value>":
        return None
    tools = image_tools.configured_tools(agent_images.image_label(image, run, "koi.tools") or None)
    try:
        return {t: tool_smoke.installed(image, t, run)[0] for t in tools}
    except subprocess.TimeoutExpired:
        raise jobs.Later(f"{image} did not answer", RETRY_HOURS) from None


def newest(have: dict[str, str | None], fetch) -> dict[str, str]:
    """{tool: version an update would install}: the newest release, never older than what the image has."""
    latest = {t: fetch(t) for t in have}
    silent = [t for t in have if not latest[t]]
    if silent:
        raise jobs.Later(f"the npm registry gave no version for {', '.join(silent)}", RETRY_HOURS)
    return {t: latest[t] if tool_versions.newer(latest[t], have[t]) else have[t] for t in have}


def _update(cfg, image: str, deadline: dt.datetime, run, fetch) -> str:
    have = installed(image, run)
    if have is None:
        return f"{image} was not built by koi; koi never changes it"
    tools, target = list(have), newest(have, fetch)
    if target == have:
        _record(cfg, have)
        return f"up to date ({tool_versions.text(have)})"
    old = last(image)
    if old.get("error") and old.get("versions") == target and old.get("project") != cfg.name and recent(old):
        return f"{tool_versions.text(target)} already failed for this image in project {old['project']}; old image kept"
    change = ", ".join(f"{t} {have[t] or 'missing'} -> {target[t]}" for t in tools if target[t] != have[t])
    try:
        checked = build_and_swap(cfg, image, tools, target, deadline, run)
    except tool_smoke.LimitReached as e:
        raise jobs.Later(f"{change} not checked: {e}; old image kept", RETRY_HOURS) from None
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        if isinstance(e, jobs.Later):
            raise
        why = "it took too long" if isinstance(e, subprocess.TimeoutExpired) else str(e)
        why = redact(why, tuple(cfg.secrets.values()))
        _record(cfg, target, f"{change}: {why}")
        raise RuntimeError(f"{change}: {why}; old image kept") from None
    _record(cfg, target)
    return f"{change} ({checked})"


def recent(rec: dict) -> bool:
    """The last update of the image (`last`) is so new that the weekly one is not close."""
    try:
        return jobs.utcnow() - dt.datetime.fromisoformat(rec["at"]) < dt.timedelta(days=OTHER_PROJECT_DAYS)
    except (KeyError, TypeError, ValueError):
        return False


def build_tag(image: str) -> str:
    """The tag a new image has until it takes over `image`."""
    return f"{image}-tools" if ":" in image.rsplit("/", 1)[-1] else f"{image}:tools"


def build_and_swap(cfg, image: str, tools: list[str], versions: dict[str, str], deadline: dt.datetime, run,
                   check: Callable = tool_smoke.check) -> str:
    """Build the image with `versions`, let `check(cfg, tag, versions, run)` look at it (it raises when the image is
    no good) and give it the real tag. Returns what the check said; the old image stays when anything fails."""
    agent_images._IMAGE_CACHE.pop(image, None)
    state = agent_images.image_state(image, run)
    if state["browser_unknown"]:  # a rebuild would drop koi-shot for good
        raise jobs.Later("could not find out whether the image has the browser", RETRY_HOURS)
    tmp = build_tag(image)
    try:
        left = max(60.0, (deadline - jobs.utcnow()).total_seconds() - CHECK_MINUTES * 60)
        p = run(docker_runner.build_command(tmp, state["browser"], tools, versions),
                capture_output=True, text=True, timeout=left)
        if p.returncode != 0:
            raise RuntimeError("the build failed: " + " ".join((p.stderr or p.stdout or "").split())[-400:])
        checked = check(cfg, tmp, versions, run)
        before = id_and_tags(image, run)[0]
        p = run(["docker", "tag", tmp, image], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"could not give the new image the tag {image}: {(p.stderr or '').strip()[-300:]}")
    finally:
        run(["docker", "rmi", tmp], capture_output=True, text=True)
        agent_images._IMAGE_CACHE.pop(image, None)
    drop_untagged(before, run)
    return checked


def drop_untagged(image_id: str, run) -> None:
    """Remove an image a newer one replaced, else one unused image a week stays on the disk."""
    if image_id and id_and_tags(image_id, run) == (image_id, "0"):
        run(["docker", "rmi", image_id], capture_output=True, text=True)  # refused while a container still uses it


def id_and_tags(ref: str, run) -> tuple[str, str]:
    p = run(["docker", "image", "inspect", "-f", "{{ .Id }}|{{ len .RepoTags }}", ref], capture_output=True, text=True)
    image_id, _, tags = (p.stdout or "").strip().partition("|") if p.returncode == 0 else ("", "", "")
    return image_id, tags


# ------------------------------------------------------------------ Needs you
def failures(cfg) -> list[dict]:
    """The failed update this project ran and nobody handled, shaped like a human action."""
    rec = last(shared_image(cfg))
    if (not rec.get("error") or rec.get("dismissed") or rec.get("project") != cfg.name
            or cfg.runner.kind != "docker" or cfg.runner.tool_versions == "pinned"):
        return []
    return [{"id": ACTION, "blocking": False, "what": f"agent tools were not updated: {rec['error']}",
             "why": "agents keep working with the old image; koi tries again in a week",
             "how": f"koi run job {JOB}"}]


def dismiss(cfg) -> None:
    """A person handled the failure. KeyError when there is none."""
    if not failures(cfg):
        raise KeyError(f"no failed tool update on {TICKET}")
    image = shared_image(cfg)
    _store(image, {**last(image), "dismissed": True})
