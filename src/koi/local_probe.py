"""`koi doctor` checks of the `local-ai` server (`local:`): reachable, model there, answers, reachable from a container.

Nothing here runs, and nothing is contacted, unless the project uses `local-ai`. `checks` is quick, because the engine's
hourly health scan runs it too; `prompt_checks` loads the model, so only a person's `koi doctor` runs it.
The server's key travels as a header or by name and is never part of a message."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from koi import local_ai, paths
from koi.config import Config

if TYPE_CHECKING:
    from koi.doctor import Check

LIST_TIMEOUT = 5
PROMPT_TIMEOUT = 60
DOCKER_TIMEOUT = 60
SHOWN_MODELS = 5
ENDPOINT, MODEL, PROMPT, CONTAINER = ("local AI endpoint", "local AI model", "local AI prompt",
                                      "local AI from containers")
LISTEN_FIX = ("on Linux make Ollama listen on all interfaces: `OLLAMA_HOST=0.0.0.0` in its systemd unit, then restart it "
              "(and keep the port closed to your network); see docs/local-ai.md")
_UNREACHED = 3  # exit code of _SCRIPT when the server did not answer; docker's own failures are 125 and up

# Runs inside the agent image. It prints only a status or an error's type, never the key, and like `_NoRedirect` it does
# not take the key to wherever a redirect points.
_SCRIPT = f"""import os, sys, urllib.error, urllib.request as u
class NoRedirect(u.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
r = u.Request(sys.argv[1])
key = os.environ.get({local_ai.KEY_ENV!r})
if key: r.add_header("Authorization", "Bearer " + key)
try: u.build_opener(u.ProxyHandler({{}}), NoRedirect).open(r, timeout={LIST_TIMEOUT}).read(1)
except urllib.error.HTTPError as e: print("HTTP", e.code); sys.exit({_UNREACHED})
except Exception as e: print(type(getattr(e, "reason", e)).__name__); sys.exit({_UNREACHED})
"""


class ProbeError(Exception):
    """The server did not give a usable answer. The text is safe to show; `code` is the HTTP status, if any."""

    def __init__(self, msg: str, code: int | None = None):
        super().__init__(msg)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would send the key on to wherever a redirect points; report the redirect instead."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _error_text(e: urllib.error.HTTPError, key: str | None) -> str:
    """`HTTP 500: <the server's own reason>`; Ollama says there that a model needs more memory."""
    try:
        err = json.loads(e.read(4096)).get("error")
        msg = err.get("message") if isinstance(err, dict) else err
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        msg = None
    msg = " ".join(msg.split()) if isinstance(msg, str) else ""
    if key:
        msg = msg.replace(key, "[hidden]")
    return f"HTTP {e.code}" + (f": {msg[:200]}" if msg else "")


def _request(url: str, key: str | None, timeout: int, body: dict | None = None) -> Any:
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = json.dumps(body).encode() if body is not None else None
    # no proxy: the server is the user's own machine or network
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise ProbeError(_error_text(e, key), e.code) from None
    except (OSError, ValueError, http.client.HTTPException) as e:  # ValueError text can hold a malformed key: type only
        reason = getattr(e, "reason", e)
        if isinstance(reason, TimeoutError):
            raise ProbeError(f"no answer in {timeout} s") from None
        raise ProbeError(getattr(reason, "strerror", None) or type(reason).__name__) from None
    try:
        return json.loads(raw)
    except ValueError:
        raise ProbeError("the answer is not JSON") from None


def list_models(base_url: str, key: str | None = None, timeout: int = LIST_TIMEOUT) -> list[str]:
    data = _request(f"{base_url.rstrip('/')}/models", key, timeout)
    rows = data.get("data") if isinstance(data, dict) else None
    if rows is None and isinstance(data, dict) and "data" in data:
        rows = []  # Ollama without any model answers `"data": null`
    if not isinstance(rows, list):
        raise ProbeError("the answer is not a model list")
    return [str(m["id"]) for m in rows if isinstance(m, dict) and m.get("id")]


def tiny_prompt(base_url: str, model: str, key: str | None = None, wire_api: str = "responses") -> str:
    """The reply to a few-token prompt on the API the agents will use; may be empty for a model that thinks first."""
    base, text = base_url.rstrip("/"), "Reply with OK"
    try:
        if wire_api == "responses":
            data = _request(f"{base}/responses", key, PROMPT_TIMEOUT,
                            {"model": model, "input": text, "max_output_tokens": 16})
            parts = [c for o in data["output"] for c in (o.get("content") or [])]
            return "".join(c.get("text") or "" for c in parts).strip()
        data = _request(f"{base}/chat/completions", key, PROMPT_TIMEOUT,
                        {"model": model, "messages": [{"role": "user", "content": text}], "max_tokens": 5})
        return (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ProbeError("the answer has no reply in it") from None


def _used_by(cfg: Config) -> list[str]:
    from koi import tool_doctor
    return tool_doctor.tools_in_use(cfg).get(local_ai.TOOL, [])


def _check(name: str, ok: bool, detail: str, fix: str = "", need: str = "") -> Check:
    """A warning; with `need` a failure is also a NEXT STEPS entry (see `doctor.Check`)."""
    from koi import doctor
    return doctor.Check(name, ok, detail, fix, required=False, tool=local_ai.TOOL if need else "", need=need)


def _endpoint_fix(e: ProbeError) -> str:
    if e.code in (401, 403):
        return f"set the server's key: {local_ai.KEY_ENV}=... in {paths.secrets_env()}"
    if e.code is not None or "answer is not" in str(e):
        return "check `local.base_url`: it must be the server's OpenAI-compatible address, usually ending in /v1"
    return "start Ollama: `ollama serve` (or your own server), or check `local.base_url`"


def _model_check(cfg: Config, models: list[str]) -> Check:
    want = cfg.local.model
    if want in models or f"{want}:latest" in models:  # Ollama adds :latest itself
        return _check(MODEL, True, want)
    more = f" and {len(models) - SHOWN_MODELS} more" if len(models) > SHOWN_MODELS else ""
    has = f"it has {', '.join(models[:SHOWN_MODELS])}{more}" if models else "it has no models"
    return _check(MODEL, False, f"{want} is not on the server; {has}",
                  f"get the model with `ollama pull {want}`, or set `local.model` to a listed name", need="other")


def _container_check(cfg: Config, key: str | None) -> Check:
    """Ask for the model list from inside the agent image, the way a run reaches the server."""
    url = local_ai.container_url(cfg.local.base_url.rstrip("/"))
    cmd = ["docker", "run", "--rm", "--pull", "never", "--add-host", f"{local_ai.HOST_ALIAS}:host-gateway"]
    env = dict(os.environ)
    if key:
        cmd += ["-e", local_ai.KEY_ENV]  # by name: the value never shows in `ps`
        env[local_ai.KEY_ENV] = key
    cmd += [cfg.runner.image, "python3", "-c", _SCRIPT, f"{url}/models"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=DOCKER_TIMEOUT, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        r, why = None, type(e).__name__
    if r is not None and r.returncode == 0:
        return _check(CONTAINER, True, f"{url} answers")
    if r is None or r.returncode != _UNREACHED:
        why = why if r is None else f"exit code {r.returncode}"
        return _check(CONTAINER, False, f"not checked: the test container did not run ({why})",
                      "fix the docker and agent image checks first")
    detail = f"{url} does not answer inside a container ({r.stdout.strip()[:80] or 'no reason given'})"
    if urlsplit(url).hostname == local_ai.HOST_ALIAS:
        return _check(CONTAINER, False, detail, LISTEN_FIX, need="other")
    return _check(CONTAINER, False, detail,
                  "check that containers can reach that address (firewall, DNS name, VPN), or use its IP in `local.base_url`",
                  need="other")


def checks(cfg: Config) -> list[Check]:
    """Endpoint, model and (docker runner) the way from a container; empty when the project does not use local-ai."""
    used_by = _used_by(cfg)
    if not used_by:
        return []
    key = cfg.secret(local_ai.KEY_ENV)
    try:
        models = list_models(cfg.local.base_url, key)
    except ProbeError as e:
        return [_check(ENDPOINT, False, f"{cfg.local.base_url}: {e}; needed by {', '.join(used_by)}", _endpoint_fix(e),
                       need="other" if e.code in (401, 403) else "server")]  # 401: only the key is missing
    out = [_check(ENDPOINT, True, f"{cfg.local.base_url} answers"), _model_check(cfg, models)]
    if cfg.runner.kind == "docker":
        out.append(_container_check(cfg, key))
    return out


def prompt_checks(cfg: Config, done: list[Check]) -> list[Check]:
    """One tiny prompt, only when `done` (what `checks` found) says the model is there."""
    if not _used_by(cfg) or not any(c.name == MODEL and c.ok for c in done):
        return []
    local, start = cfg.local, time.monotonic()
    try:
        reply = tiny_prompt(local.base_url, local.model, cfg.secret(local_ai.KEY_ENV), local.wire_api)
    except ProbeError as e:
        return [_check(PROMPT, False, str(e),
                       "the model may be too large for this machine's memory (try a smaller one), or the server does not "
                       f"offer `local.wire_api: {local.wire_api}` (agents need `responses`: update the server)")]
    said = f'replied "{reply[:40]}"' if reply else "answered"
    return [_check(PROMPT, True, f"{local.model} {said} in {time.monotonic() - start:.0f} s")]
