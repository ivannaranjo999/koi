"""The `local:` project section: one OpenAI-compatible server on your own hardware (Ollama, llama.cpp, LM Studio, vLLM).

Pure (no I/O): config, validation, settings specs and what a `tool: local-ai` run gets. The executor that builds the
command is `koi.executors.local_ai`."""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from koi.executors.codex import _toml

TOOL = "local-ai"
KEY_ENV = "KOI_LOCAL_API_KEY"  # optional secret: only servers that ask for a key need it (Ollama does not)
BASE_URL_ENV, MODEL_ENV, WIRE_API_ENV = "KOI_LOCAL_BASE_URL", "KOI_LOCAL_MODEL", "KOI_LOCAL_WIRE_API"
WIRE_APIS = ("responses", "chat")
HOST_ALIAS = "host.docker.internal"  # the host as seen from a container (`--add-host` in runners/docker.py)
_LOOPBACK = ("localhost", "127.0.0.1", "::1")
_PROVIDER = "koi_local"


@dataclass
class LocalConfig:
    base_url: str = "http://localhost:11434/v1"  # as seen from the host
    model: str = ""
    wire_api: str = "responses"


SETTINGS: tuple[type, dict[str, tuple]] = (LocalConfig, {
    "base_url": ("str", "local", "address of the OpenAI-compatible server as seen from this machine (`localhost` is "
                 "rewritten for agent containers); the server must also listen beyond 127.0.0.1 for the docker runner", {}),
    "model": ("str", "local", "model name on that server, e.g. qwen2.5-coder:14b, for every tier without a `models.tools.local-ai.<tier>`; required before `local-ai` can be "
              "the `tool`, the `fallback_tool` or a stage's tool", {}),
    "wire_api": ("enum", "local", "API the server speaks: responses (/responses) or chat (/chat/completions); "
                 "current Codex CLI versions refuse chat, so use it only with an old CODEX_VERSION", {"choices": WIRE_APIS}),
})


def build(raw: Any) -> LocalConfig:
    """`local:` of a project config; a missing section means the defaults."""
    if raw is None:
        return LocalConfig()
    if not isinstance(raw, dict):
        raise ValueError("local must be a mapping with base_url, model and wire_api")
    unknown = set(raw) - {f.name for f in fields(LocalConfig)}
    if unknown:
        raise ValueError(f"unknown local keys: {', '.join(sorted(map(str, unknown)))}")
    cfg = LocalConfig(**raw)
    for f in fields(LocalConfig):
        if not isinstance(getattr(cfg, f.name), str):
            raise ValueError(f"local.{f.name} must be text")
    _check_url(cfg.base_url)
    if cfg.wire_api not in WIRE_APIS:
        raise ValueError(f"local.wire_api must be one of {', '.join(WIRE_APIS)} (got {cfg.wire_api!r})")
    return cfg


def _check_url(url: str) -> None:
    """The value is not repeated in the errors: it could hold a password."""
    bad = ValueError("local.base_url must be an http:// or https:// address, e.g. http://localhost:11434/v1")
    if not url.startswith(("http://", "https://")) or any(c.isspace() for c in url):
        raise bad
    try:
        parts = urlsplit(url)
        host, _port = parts.hostname, parts.port  # .port raises on a bad port
    except ValueError:
        raise bad from None
    if not host:
        raise bad
    if "@" in parts.netloc:
        raise ValueError(f"local.base_url must not contain a login; put the server's key in {KEY_ENV}")


def validate(cfg: Any) -> None:
    """Raise when something in the project runs on local-ai and no model is named."""
    used = {cfg.tool, cfg.fallback_tool, *(s.tool for s in cfg.workflow.stages)}
    if TOOL in used and not cfg.local.model.strip():
        raise ValueError("local-ai needs local.model (e.g. qwen2.5-coder:14b)")


def container_url(url: str) -> str:
    """The same server as seen from a container: a loopback host becomes `host.docker.internal`."""
    parts = urlsplit(url)
    if parts.hostname not in _LOOPBACK:
        return url
    netloc = HOST_ALIAS + (f":{parts.port}" if parts.port is not None else "")
    return urlunsplit(parts._replace(netloc=netloc))


def codex_overrides(cfg_local: LocalConfig, url: str, key_set: bool) -> list[str]:
    """Codex `-c` arguments that select the server; the key is only ever named, never written."""
    provider = {"name": "koi local", "base_url": url, "wire_api": cfg_local.wire_api}
    if key_set:
        provider["env_key"] = KEY_ENV
    out = ["-c", f"model_provider={_toml(_PROVIDER)}"]
    for key, value in provider.items():
        out += ["-c", f"model_providers.{_PROVIDER}.{key}={_toml(value)}"]
    return out


def run_settings(cfg: Any, tool: str) -> tuple[str, dict[str, str], list[str]]:
    """(model, env, secret names) a run of `tool` gets from `local:`; empty for every other tool."""
    if tool != TOOL:
        return "", {}, []
    local = cfg.local
    url = container_url(local.base_url) if cfg.runner.kind == "docker" else local.base_url
    return (local.model, {BASE_URL_ENV: url, MODEL_ENV: local.model, WIRE_API_ENV: local.wire_api},
            [KEY_ENV] if cfg.secret(KEY_ENV) else [])
