"""koi manages its own install: `koi update` and `koi uninstall`.

install.sh records how koi was installed in `~/.koi/state/install.json`:
`{"method": "uv"|"pipx"|"venv", "source": "<git url>", "version": "...", "bin": "<koi path>", "installed": "<iso>"}`.
No file means a developer (editable) install: koi then leaves updating to you.

Planning functions are pure; executors take an injectable `run` callable (like `subprocess.run`), so tests
never touch Docker, the network or pip.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from koi import config as config_mod, paths

DEFAULT_REPO = "https://github.com/ivannaranjo999/koi"
PACKAGE_NAME = "koi-factory"
METHODS = ("uv", "pipx", "venv")
AGENT_IMAGE_REPO = "koi-agent"
NOT_INSTALLED = "koi was not installed by install.sh; update it yourself (git pull / pip install -U)"

_SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


# ------------------------------------------------------------ install.json
def install_path(home: Path | None = None) -> Path:
    return paths.install_json(home)


def read_install(home: Path | None = None) -> dict | None:
    """The install record, or None for a developer install (no file, unreadable or unknown method)."""
    try:
        data = json.loads(install_path(home).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("method") not in METHODS:
        return None
    return data


def write_install(data: dict, home: Path | None = None) -> Path:
    path = install_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    tmp.replace(path)
    return path


# ---------------------------------------------------------- source choice
def latest_tag(lines) -> str | None:
    """Highest semver tag in `git ls-remote --tags --refs` output; other tags are ignored."""
    best = None
    for line in lines:
        ref = line.split()[-1] if line.split() else ""
        name = ref.removeprefix("refs/tags/")
        m = _SEMVER.match(name)
        if m:
            key = tuple(int(x) for x in m.groups())
            if best is None or key > best[0]:
                best = (key, name)
    return best[1] if best else None


def select_source(install: dict, version: str | None, tags) -> tuple[str, str, str | None]:
    """(url, ref, note). Explicit version -> tag vX; else the highest semver tag; else branch main."""
    url = install.get("source") or DEFAULT_REPO
    if version:
        return url, "v" + version.strip().removeprefix("v"), None
    tag = latest_tag(tags)
    if tag:
        return url, tag, None
    return url, "main", "no release tags found: updating from the main branch"


def update_command(method: str, url: str, ref: str, home: Path | None = None) -> list[str]:
    """argv that installs `ref` with the recorded method (never switches method)."""
    spec = f"git+{url}@{ref}"
    if method == "uv":
        return ["uv", "tool", "install", "--force", spec]
    if method == "pipx":
        return ["pipx", "install", "--force", spec]
    if method == "venv":
        return [str(paths.venv_dir(home) / "bin" / "pip"), "install", "--upgrade", spec]
    raise ValueError(f"unknown install method {method!r}")


# ------------------------------------------------------------------ images
def image_label(image: str, run=subprocess.run, key: str = "koi.code") -> str | None:
    """The image's label `key` (default koi.code); None if the image does not exist."""
    p = run(["docker", "image", "inspect", "-f", '{{ index .Config.Labels "%s" }}' % key, image],
            capture_output=True, text=True)
    return (p.stdout or "").strip() if p.returncode == 0 else None


_IMAGE_CACHE: dict[str, tuple[float, dict]] = {}
IMAGE_CACHE_SECONDS = 60
STALE_IMAGE_TEXT = "agent image is older than the code: run `koi system image build`"
STALE_LABEL_TEXT = "agent image has no koi.browser label (built by an older koi): run `koi system image build`"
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


def rebuild_stale_image(image: str, run=subprocess.run, build=None) -> str:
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
    if build(tmp, browser, **kw) != 0:
        raise RuntimeError(f"build of {tmp} failed; {image} kept (run `koi system image build` to see why)")
    p = run(["docker", "tag", tmp, image], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"retag {tmp} -> {image} failed; {image} kept")
    run(["docker", "rmi", tmp], capture_output=True, text=True)
    _IMAGE_CACHE.pop(image, None)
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
    """Agent image tags in use: the default plus every project's runner image."""
    tags = {f"{AGENT_IMAGE_REPO}:latest"}
    for name in config_mod.projects():
        try:
            tags.add(config_mod.load(name).runner.image)
        except Exception:
            continue
    return sorted(tags)


def rebuild_agent_images(run=subprocess.run, build=None, say=print) -> list[str]:
    """Rebuild existing agent images whose koi.code label differs from the shipped files. Returns rebuilt tags."""
    from koi import image_tools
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
        if (build(tag, tools=tools) if tools else build(tag)) != 0:
            say(f"agent image {tag}: build failed; run `koi system image build --tag {tag}`")
        else:
            rebuilt.append(tag)
    return rebuilt


# ----------------------------------------------------------------- update
def koi_command(install: dict | None) -> list[str]:
    """How to start the (new) koi: the recorded bin, else `koi` on PATH, else this interpreter."""
    b = (install or {}).get("bin")
    if b and Path(b).exists():
        return [b]
    found = shutil.which("koi")
    return [found] if found else [sys.executable, "-m", "koi"]


def stop_pid(pid: int, kill=os.kill, alive=None, wait_s: float = 60.0) -> bool:
    from koi.cli import _pid_alive

    alive = alive or _pid_alive
    kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if not alive():
            return True
        time.sleep(0.5)
    return not alive()


def update(version: str | None = None, restart: bool = True, run=subprocess.run, say=print,
           pid_alive=None, stop=stop_pid, rebuild=rebuild_agent_images, dashboard_ensure=None) -> int:
    """`koi update`: install the new version with the recorded method, refresh images, restart koi."""
    install = read_install()
    if install is None:
        say(NOT_INSTALLED)
        return 1
    url = install.get("source") or DEFAULT_REPO
    tags: list[str] = []
    if not version:
        try:
            p = run(["git", "ls-remote", "--tags", "--refs", url], capture_output=True, text=True)
            if p.returncode == 0:
                tags = (p.stdout or "").splitlines()
            else:
                say(f"could not list tags of {url}: {(p.stderr or '').strip()[-300:]}")
        except OSError as e:
            say(f"could not list tags (git missing?): {e}")
    url, ref, note = select_source(install, version, tags)
    if note:
        say(note)
    argv = update_command(install["method"], url, ref)
    say(f"updating koi to {ref} with {install['method']}: {' '.join(argv)}")
    try:
        p = run(argv)
    except OSError as e:
        say(f"update failed: {e}")
        return 1
    if p.returncode != 0:
        say(f"update failed (exit {p.returncode}); koi is unchanged")
        return 1
    write_install({**install, "source": url, "version": ref.removeprefix("v"),
                   "updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})

    if not docker_ok(run):
        say("docker is not available: skipped refreshing the agent image and the dashboard")
    else:
        rebuild(run=run, say=say)
        gcfg = config_mod.load_global()
        if gcfg.dashboard:
            try:
                if dashboard_ensure is None:
                    from koi import dashboard
                    dashboard_ensure = dashboard.ensure
                say(f"dashboard: {dashboard_ensure(gcfg)}")
            except Exception as e:
                say(f"dashboard not refreshed: {e}")

    if restart:
        if pid_alive is None:
            from koi.cli import _pid_alive as pid_alive
        pid = pid_alive()
        if pid:
            say(f"restarting koi (pid {pid}) with the new version")
            if not stop(pid):
                say("koi is still stopping its runs; start it again with `koi up -d` when it has stopped")
                return 1
            p = run([*koi_command(install), "up", "-d"])
            if p.returncode != 0:
                say("could not start koi again: run `koi up -d`")
                return 1
    say(f"koi is now {ref}")
    return 0


# -------------------------------------------------------------- uninstall
@dataclass
class Step:
    description: str
    action: Callable[[], object] = field(repr=False, default=lambda: None)
    path: Path | None = None  # set for steps that delete a file or folder


def _inside(path: Path, root: Path) -> bool:
    try:
        Path(os.path.abspath(path)).relative_to(os.path.abspath(root))
        return True
    except ValueError:
        return False


def safe_target(path: Path, home: Path, bin_path: str | None) -> bool:
    """A deletion target must lie inside the koi home, be the recorded bin, or be a symlink into it."""
    if _inside(path, home):
        return True
    if bin_path and os.path.abspath(path) == os.path.abspath(bin_path):
        return True
    return path.is_symlink() and _inside(Path(os.path.realpath(path)), home)


def _remove_path(path: Path, home: Path, bin_path: str | None) -> None:
    if not safe_target(path, home, bin_path):
        raise RuntimeError(f"refusing to delete {path}: outside {home}")
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.exists():
        shutil.rmtree(path)


def what_is_lost(home: Path) -> list[str]:
    """Human summary of the data inside the koi home (for --purge and the prompt)."""
    tickets = sum(1 for _ in home.glob("projects/*/board/*.md"))
    dbs = sorted(home.glob("state/projects/*/koi.db"))
    envs = sorted(home.glob("config/*.env")) + sorted(home.glob("config/projects/*.env"))
    lines = [f"{tickets} ticket(s) in {len(list(home.glob('projects/*/board')))} project board(s)",
             f"run history in {len(dbs)} project database(s)"]
    lines.append(f"{len(envs)} .env file(s) with tokens: " + ", ".join(str(e) for e in envs) if envs
                 else "no .env files")
    return lines


def plan_uninstall(install: dict | None, home: Path, *, delete_home: bool = False, pid: int | None = None,
                   containers=(), images=(), dashboard_image: str = "koi-dash:latest",
                   unit: Path | None = None, local_bin: Path | None = None, project_repos=(),
                   run=subprocess.run, stop=stop_pid, service_uninstall=None) -> list[Step]:
    """Ordered uninstall steps. Building the plan has no side effects; each step's action does the work."""
    method = (install or {}).get("method")
    bin_path = (install or {}).get("bin")
    venv = home / "venv"
    steps: list[Step] = []
    if pid:
        steps.append(Step(f"stop koi (pid {pid})", lambda: stop(pid)))
    names = [c for c in containers if c.startswith("koi-")]
    if names:
        steps.append(Step("remove containers: " + ", ".join(names),
                          lambda: run(["docker", "rm", "-f", *names], capture_output=True, text=True)))
    imgs = [i for i in images if i.split(":")[0] == AGENT_IMAGE_REPO or i == dashboard_image]
    if imgs:
        steps.append(Step("remove images: " + ", ".join(imgs),
                          lambda: run(["docker", "rmi", "-f", *imgs], capture_output=True, text=True)))
    if unit is not None and unit.exists():
        if service_uninstall is None:
            from koi import service
            service_uninstall = service.uninstall
        steps.append(Step(f"remove the login service ({unit})", service_uninstall))
    if method == "uv":
        argv = ["uv", "tool", "uninstall", PACKAGE_NAME]
        steps.append(Step("uninstall the tool: " + " ".join(argv), lambda: run(argv)))
    elif method == "pipx":
        argv = ["pipx", "uninstall", PACKAGE_NAME]
        steps.append(Step("uninstall the tool: " + " ".join(argv), lambda: run(argv)))
    if local_bin is not None and (local_bin.is_symlink() or local_bin.exists()):
        into_venv = local_bin.is_symlink() and _inside(Path(os.path.realpath(local_bin)), venv)
        if into_venv or (bin_path and os.path.abspath(local_bin) == os.path.abspath(bin_path)):
            steps.append(Step(f"remove {local_bin}", lambda: _remove_path(local_bin, home, bin_path), local_bin))
    if delete_home:
        inside = [r for r in project_repos if _inside(Path(r), home)]
        if inside:
            steps.append(Step(f"keep {home}: project repositories live inside it ({', '.join(map(str, inside))})"))
        else:
            steps.append(Step(f"delete {home} (tickets, history, tokens)",
                              lambda: _remove_path(home, home, bin_path), home))
    else:
        steps.append(Step(f"keep {home} (tickets, history and .env tokens; --purge deletes it)"))
    if method == "venv":
        steps.append(Step(f"delete {venv}", lambda: _remove_path(venv, home, bin_path), venv))
    for s in steps:
        if s.path is not None and not safe_target(s.path, home, bin_path):
            raise RuntimeError(f"refusing to plan deletion of {s.path}: outside {home}")
    return steps


def _docker_names(args: list[str], run=subprocess.run) -> list[str]:
    try:
        p = run(["docker", *args], capture_output=True, text=True)
    except OSError:
        return []
    return [line.strip() for line in (p.stdout or "").splitlines() if line.strip()] if p.returncode == 0 else []


def discover(run=subprocess.run) -> dict:
    """What is on this machine (read-only): koi containers and images, the service unit, ~/.local/bin/koi."""
    from koi import service

    repos = []
    for name in config_mod.projects():
        try:
            repos.append(config_mod.load(name).repo)
        except Exception:
            continue
    return {
        "containers": [c for c in _docker_names(["ps", "-a", "--format", "{{.Names}}"], run) if c.startswith("koi-")],
        "images": _docker_names(["images", "--format", "{{.Repository}}:{{.Tag}}"], run),
        "dashboard_image": config_mod.load_global().dashboard_image,
        "unit": service.unit_path(),
        "local_bin": Path.home() / ".local" / "bin" / "koi",
        "project_repos": repos,
    }
