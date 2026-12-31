"""The agent image: its state (stale, browser, tools), rebuilds and the tags in use."""

from __future__ import annotations

import subprocess
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator

from koi import config as config_mod

AGENT_IMAGE_REPO = "koi-agent"
BUILD_LOCK = threading.Lock()  # one image build at a time: `tool_update` builds on a worker thread


def image_label(image: str, run=subprocess.run, key: str = "koi.code") -> str | None:
    """The image's label `key` (default koi.code); None if the image does not exist."""
    p = run(["docker", "image", "inspect", "-f", '{{ index .Config.Labels "%s" }}' % key, image],
            capture_output=True, text=True)
    return (p.stdout or "").strip() if p.returncode == 0 else None


_IMAGE_CACHE: dict[str, tuple[float, dict]] = {}
IMAGE_CACHE_SECONDS = 60
STALE_IMAGE_TEXT = "agent image is older than the code: run `koi run image`"
STALE_LABEL_TEXT = "agent image has no koi.browser label (built by an older koi): run `koi run image`"
_BROWSER_PROBE: dict[str, bool] = {}  # image id -> has koi-shot; only probed when the koi.browser label is missing
_PROBE_FAILED_AT: dict[str, float] = {}  # image id -> when a probe last gave no answer
PROBE_RETRY_SECONDS = 300


def _probe_browser(image: str, image_id: str, run=subprocess.run,
                   now: Callable[[], float] = time.monotonic) -> bool | None:
    """Whether the image has `koi-shot`, found by running it once (cached per image id; a rebuilt image has a new id).

    Returns None when the probe gave no answer (docker error, timeout, OSError). That is not cached as an
    answer, but it is not retried for PROBE_RETRY_SECONDS, so the coordinator's state checks do not each start
    a container."""
    if image_id in _BROWSER_PROBE:
        return _BROWSER_PROBE[image_id]
    failed = _PROBE_FAILED_AT.get(image_id)
    if failed is not None and now() - failed < PROBE_RETRY_SECONDS:
        return None
    try:
        p = run(["docker", "run", "--rm", "--entrypoint", "sh", image, "-c", "command -v koi-shot"],
                capture_output=True, text=True, timeout=60)
        # 0: found; 1: `command -v` did not find it; 127: the image has no `sh`. Anything else (125 docker
        # error, 126 cannot run) is no answer.
        has = {0: True, 1: False, 127: False}.get(p.returncode)
    except (OSError, subprocess.SubprocessError):
        has = None
    if has is None:
        if image_id:
            _PROBE_FAILED_AT[image_id] = now()
        return None
    if image_id:
        _BROWSER_PROBE[image_id] = has
    return has


def _missing_tools(image: str, run) -> list[str]:
    """Configured tools the image lacks (its `koi.tools` label vs config); [] when config cannot be read."""
    from koi import image_tools

    try:
        label = image_label(image, run, "koi.tools") or None
        return image_tools.missing_tools(label, image_tools.configured_tools(label))
    except Exception:
        return []


def image_state(image: str, run=subprocess.run, now: Callable[[], float] = time.monotonic) -> dict:
    """`{exists, stale, browser, label_missing, browser_unknown, missing_tools}` for an agent image; never raises (no docker or no
    image: exists False).

    stale = its `koi.code` label differs from the hash of `agent_image/`; browser = the `koi.browser` label is 1,
    or, when that label is missing (an image built before it), whether `koi-shot` is in the image (probed once per
    image id). label_missing = the image has no `koi.browser` label, so `rebuild_stale_image` rebuilds it.
    browser_unknown = the label is missing and the probe gave no answer, so `browser` is only a guess.
    Cached in-process for 60 s."""
    hit = _IMAGE_CACHE.get(image)
    if hit and now() - hit[0] < IMAGE_CACHE_SECONDS:
        return dict(hit[1])
    state = {"exists": False, "stale": False, "browser": False, "label_missing": False, "browser_unknown": False,
             "missing_tools": []}
    try:
        p = run(["docker", "image", "inspect", "-f",
                 '{{ index .Config.Labels "koi.code" }}|{{ index .Config.Labels "koi.browser" }}|{{ .Id }}', image],
                capture_output=True, text=True, timeout=20)
        if p.returncode == 0:
            code, _, rest = (p.stdout or "").strip().partition("|")
            browser, _, image_id = rest.partition("|")
            browser, image_id = browser.strip(), image_id.strip()
            from koi.runners import docker as docker_runner
            label_missing = browser not in ("0", "1")
            probed = _probe_browser(image, image_id, run, now) if label_missing else None
            state = {"exists": True, "stale": code != docker_runner.agent_image_hash(),
                     "browser": bool(probed) if label_missing else browser == "1",
                     "label_missing": label_missing, "browser_unknown": label_missing and probed is None,
                     "missing_tools": _missing_tools(image, run)}
    except (OSError, subprocess.SubprocessError):
        pass
    _IMAGE_CACHE[image] = (now(), state)
    return dict(state)


def kept_versions(image: str, tools: list[str], run=subprocess.run) -> dict:
    """Tool versions a rebuild must keep: the ones `tool_update` installed (the image's label) that are newer than
    the Dockerfile's pins. Empty with `runner.tool_versions: pinned`."""
    from koi import image_tools, tool_versions

    have = tool_versions.parse_label(image_label(image, run, tool_versions.LABEL))
    if not have or image_tools.pinned(image):
        return {}
    return {t: v for t, v in have.items() if t in tools and tool_versions.newer(v, tool_versions.pin(t))}


@contextmanager
def replacing(image: str, tmp: str, run=subprocess.run) -> Iterator[Callable[[str], None]]:
    """The one way a new image takes the place of `image`: build it under the tag `tmp` in this block, check it, then
    call the function this gives. That moves the tag `image` to the new one, or raises RuntimeError with the caller's
    sentence and Docker's reason. Until then, and when anything fails, `image` stays the old one; `tmp` always goes."""
    def swap_in(failed: str) -> None:
        p = run(["docker", "tag", tmp, image], capture_output=True, text=True)
        if p.returncode != 0:
            why = (getattr(p, "stderr", "") or "").strip()[-300:]
            raise RuntimeError(f"{failed}: {why}" if why else failed)

    try:
        yield swap_in
    finally:
        _IMAGE_CACHE.pop(image, None)
        run(["docker", "rmi", tmp], capture_output=True, text=True)


def rebuild_stale_image(image: str, run=subprocess.run, build=None) -> str:
    """Bring the image a project uses up to date: the shared agent image, then the project's own one when it has one.
    Returns a one-line result; raises RuntimeError when a build fails (the old image stays)."""
    from koi import project_image

    base = project_image.base_of(image, run)
    done = _rebuild_shared(base, run, build)
    if base == image or not docker_ok(run):
        return done
    if not BUILD_LOCK.acquire(blocking=False):
        return f"{done}; {image}: another image build is running; nothing done"
    try:
        return f"{done}; {project_image.rebuild(image, run) or f'{image}: up to date'}"
    finally:
        BUILD_LOCK.release()


def _rebuild_shared(image: str, run, build) -> str:
    """Rebuild an agent image that is stale or has no `koi.browser` label, under a temporary tag, then retag
    (the old image works until then).

    Keeps the image's browser choice (probed from the image when the label is missing). Returns a one-line
    result; raises RuntimeError when the build or retag fails (the old image stays)."""
    from koi import image_tools
    from koi.runners import docker as docker_runner

    build = build or docker_runner.build_image
    try:
        up = bool(docker_ok(run))
    except Exception:
        up = False
    if not up:
        return "docker not available; nothing to do"
    _IMAGE_CACHE.pop(image, None)
    st = image_state(image, run)
    if not st["exists"]:
        return f"{image}: not built here; nothing to do"
    if not st["stale"] and not st["label_missing"] and not st["missing_tools"]:
        return f"{image}: up to date"
    if st["browser_unknown"]:  # rebuilding now would drop koi-shot for good (the new image is labelled 0)
        raise RuntimeError(f"{image}: could not probe the image for koi-shot (docker error); image kept, will retry")
    browser = st["browser"]
    tmp = f"{image}-new" if ":" in image else f"{image}:new"
    label = image_label(image, run, "koi.tools") or None
    tools = image_tools.configured_tools(label)
    kw = {"tools": tools} if image_tools.label_valid(label) or tools != ["claude"] else {}  # else the old call
    versions = kept_versions(image, tools, run)
    if versions:
        kw["versions"] = versions
    if not BUILD_LOCK.acquire(blocking=False):
        return f"{image}: another image build is running; nothing done"
    try:
        with replacing(image, tmp, run) as swap_in:
            if build(tmp, browser, **kw) != 0:
                raise RuntimeError(f"build of {tmp} failed; {image} kept (run `koi run image` to see why)")
            swap_in(f"retag {tmp} -> {image} failed; {image} kept")
    finally:
        BUILD_LOCK.release()
    why = "stale" if st["stale"] else "no koi.browser label" if st["label_missing"] else "tools changed"
    added = image_tools.missing_tools(label, tools)
    return f"{image}: rebuilt ({'with' if browser else 'without'} browser; {why}" + (
        f"; added {', '.join(added)})" if added else ")")


def docker_ok(run=subprocess.run) -> bool:
    try:
        return run(["docker", "info"], capture_output=True, text=True).returncode == 0
    except OSError:
        return False


def agent_images() -> list[str]:
    """Shared agent image tags in use: the default plus every project's runner image, or the one its own is built on."""
    from koi import project_image

    tags = {f"{AGENT_IMAGE_REPO}:latest"}
    for name in config_mod.projects():
        try:
            tags.add(project_image.base_of(config_mod.load(name).runner.image))
        except Exception:
            continue
    return sorted(tags)


def rebuild_agent_images(run=subprocess.run, build=None, say=print) -> list[str]:
    """Rebuild existing agent images whose koi.code label differs from the shipped files, then the projects' own images
    on them. Returns the rebuilt shared tags."""
    from koi import image_tools, project_image
    from koi.runners import docker as docker_runner

    build = build or docker_runner.build_image
    code = docker_runner.agent_image_hash()
    rebuilt = []
    for tag in agent_images():
        label = image_label(tag, run)
        if label is None:
            continue  # never built here (e.g. local runner): nothing to refresh
        if label == code:
            say(f"agent image {tag}: up to date")
            continue
        say(f"agent image {tag}: rebuilding (agent_image/ changed)")
        tlabel = image_label(tag, run, "koi.tools") or None
        tools = image_tools.configured_tools(tlabel)
        if not image_tools.label_valid(tlabel) and tools == ["claude"]:
            tools = None  # no label, claude only: the Dockerfile default
        kw = {"tools": tools} if tools else {}
        versions = kept_versions(tag, tools or ["claude"], run)
        if versions:
            kw["versions"] = versions
        if build(tag, **kw) != 0:
            say(f"agent image {tag}: build failed; run `koi run image --tag {tag}`")
        else:
            rebuilt.append(tag)
    project_image.rebuild_all(None, run, say)
    return rebuilt
