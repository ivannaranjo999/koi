"""Versions of the agent CLIs in the agent image: which package, which build argument, what is newest (T-434).

No docker calls here. A new tool in `IMAGE_TOOLS` needs one line in `PACKAGES`; the rest of the update follows from it."""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

from koi.runners import docker as docker_runner

LABEL = "koi.tool_versions"  # image label, e.g. `claude=2.1.400,codex=0.60.1`; only on images built with named versions
REGISTRY = "https://registry.npmjs.org"
CACHE_SECONDS = 6 * 3600
_CACHE: dict[str, tuple[float, str]] = {}


@dataclass(frozen=True)
class Package:
    npm: str
    build_arg: str  # the Dockerfile ARG that takes the version
    binary: str


PACKAGES = {
    "claude": Package("@anthropic-ai/claude-code", "CLAUDE_CODE_VERSION", "claude"),
    "codex": Package("@openai/codex", "CODEX_VERSION", "codex"),
    "copilot": Package("@github/copilot", "COPILOT_VERSION", "copilot"),
    "gemini": Package("@google/gemini-cli", "GEMINI_VERSION", "gemini"),
}
_VERSION = re.compile(r"\d+(?:\.\d+)+(?:-[0-9A-Za-z.]+)?")


def find(text: str | None) -> str | None:
    """The first version number in a text such as `2.1.355 (Claude Code)`."""
    m = _VERSION.search(text or "")
    return m.group(0) if m else None


def _key(version: str) -> tuple:
    core, _, pre = version.partition("-")
    return tuple(int(n) for n in core.split(".")), not pre, pre  # a pre-release sorts before its release


def newer(a: str, b: str | None) -> bool:
    """Whether version `a` is newer than `b`; anything is newer than a `b` that is no version."""
    if find(b) != b or b is None:
        return True
    return find(a) == a and _key(a) > _key(b)


def pin(tool: str) -> str | None:
    """The version the Dockerfile names for a tool (`latest` for a tool it does not pin)."""
    m = re.search(rf"^ARG {PACKAGES[tool].build_arg}=(\S+)", (docker_runner.image_dir() / "Dockerfile").read_text(), re.M)
    return m.group(1) if m else None


def build_args(versions: dict[str, str]) -> list[str]:
    """`docker build` arguments that install exactly these versions and record them in the image's label."""
    out: list[str] = []
    for tool, version in versions.items():
        out += ["--build-arg", f"{PACKAGES[tool].build_arg}={version}"]
    return out + ["--label", f"{LABEL}=" + ",".join(f"{t}={v}" for t, v in versions.items())] if out else []


def parse_label(label: str | None) -> dict[str, str]:
    """The label back as {tool: version}; unknown tools and broken entries are left out."""
    pairs = (part.partition("=") for part in (label or "").split(","))
    return {t: v for t, _, v in pairs if t in PACKAGES and find(v) == v}


def text(versions: dict[str, str]) -> str:
    return ", ".join(f"{t} {v}" for t, v in versions.items())


def fetch(tool: str, timeout: float = 15) -> str | None:
    """The version npm gives to new installs (`latest`); None when the registry has no usable answer."""
    url = f"{REGISTRY}/{urllib.parse.quote(PACKAGES[tool].npm, safe='@')}/latest"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 - fixed https address
            version = str(json.load(r).get("version") or "")
    except (OSError, ValueError, AttributeError):
        return None
    return version if find(version) == version else None


def newest(tool: str) -> str | None:
    """`fetch` for views: an answer is reused for 6 hours, because the health scan runs the doctor every hour."""
    hit = _CACHE.get(tool)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    version = fetch(tool, timeout=5)
    if version:
        _CACHE[tool] = (time.monotonic(), version)
    return version
