"""Token-free health check of one MCP server: `initialize` + `tools/list`, no AI.

Pure function `probe()`; `popen` / `urlopen` are injectable so tests need no Docker or network.
Errors are cut to 300 chars and never contain a secret value.
"""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from koi.mcp_usage import estimate_tokens

PROTOCOL = "2025-03-26"
MAX_PAGES = 5


@dataclass
class ProbeResult:
    server: str
    status: str = "down"  # ok | slow | down
    error_kind: str | None = None  # timeout|auth|missing_binary|missing_env|unreachable|protocol
    error: str = ""
    latency_ms: int = 0
    server_name: str = ""
    server_version: str = ""
    tools: list[str] = field(default_factory=list)
    checked_at: str = ""
    schema_tokens: int = 0  # estimated tokens of the whole tools/list result (chars / 4)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ProbeResult":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


class ProbeError(Exception):
    def __init__(self, kind: str, msg: str = ""):
        super().__init__(msg)
        self.kind, self.msg = kind, msg


def _version() -> str:
    try:
        from koi import _read_version
        return _read_version()
    except Exception:  # noqa: BLE001
        return "0"


def _scrub(text: str, secrets: Mapping[str, str]) -> str:
    for v in sorted((v for v in secrets.values() if v), key=len, reverse=True):
        text = text.replace(v, "***")
    return text[:300]


def localhost_warning(server: Any, runner_kind: str) -> str | None:
    if runner_kind != "docker" or server.transport not in ("http", "sse"):
        return None
    host = (urlparse(server.url).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return (f"{server.name}: url points at {host}; inside the Docker container that is the "
                "container itself, not your machine, so the server will be unreachable in runs")
    return None


def _missing_env(server: Any, secrets: Mapping[str, str]) -> str | None:
    for n in [*server.secret_env, *server.secret_headers.values()]:
        if not secrets.get(n):
            return n
    return None


def _request_msg(id_: int | None, method: str, params: dict | None = None) -> dict:
    m: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if id_ is not None:
        m["id"] = id_
    if params is not None:
        m["params"] = params
    return m


def _init_params() -> dict:
    return {"protocolVersion": PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "koi", "version": _version()}}


def _unwrap(resp: Any) -> dict:
    if not isinstance(resp, dict):
        raise ProbeError("protocol", "response is not a JSON-RPC object")
    if "error" in resp:
        e = resp["error"]
        raise ProbeError("protocol", f"JSON-RPC error: {e.get('message', e) if isinstance(e, dict) else e}")
    r = resp.get("result")
    if not isinstance(r, dict):
        raise ProbeError("protocol", "response has no result")
    return r


def _handshake(call: Callable[[dict], dict | None], info: ProbeResult) -> None:
    """Shared by stdio and http: `call(msg)` sends and returns the response (None for notifications)."""
    r = _unwrap(call(_request_msg(1, "initialize", _init_params())))
    si = r.get("serverInfo") or {}
    info.server_name = str(si.get("name", ""))
    info.server_version = str(si.get("version", ""))
    call(_request_msg(None, "notifications/initialized"))
    cursor, n, chars = None, 2, []
    for _ in range(MAX_PAGES):
        res = _unwrap(call(_request_msg(n, "tools/list", {"cursor": cursor} if cursor else {})))
        n += 1
        info.tools += [str(t.get("name")) for t in res.get("tools", []) if isinstance(t, dict)]
        chars += [json.dumps(t) for t in res.get("tools", []) if isinstance(t, dict)]
        cursor = res.get("nextCursor")
        if not cursor:
            break
    info.schema_tokens = estimate_tokens("".join(chars))


# ---------------------------------------------------------------- stdio

def _stdio_argv_env(server: Any, secrets: Mapping[str, str], runner_kind: str, image: str,
                    cname: str) -> tuple[list[str], dict[str, str]]:
    env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
    env.update(server.env)
    env.update({n: secrets[n] for n in server.secret_env})
    if runner_kind != "docker":
        return [server.command, *server.args], env
    argv = ["docker", "run", "-i", "--rm", "--name", cname, "--entrypoint", server.command]
    for k in [*server.env, *server.secret_env]:
        argv += ["-e", k]  # name only: the value travels in the child's environment
    return argv + [image, *server.args], env


def _kill(proc: Any, runner_kind: str, cname: str) -> None:
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass
    for s in (proc.stdin, proc.stdout, proc.stderr):
        try:
            s and s.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.wait(timeout=2)
    except Exception:  # noqa: BLE001
        pass
    if runner_kind == "docker":
        try:
            subprocess.run(["docker", "rm", "-f", cname], capture_output=True, timeout=10, check=False)
        except Exception:  # noqa: BLE001
            pass


def _probe_stdio(server: Any, secrets: Mapping[str, str], runner_kind: str, image: str,
                 deadline: float, popen: Callable, info: ProbeResult) -> None:
    cname = re.sub(r"[^A-Za-z0-9_.-]", "-", f"koi-mcp-probe-{server.name}-{os.getpid()}-{uuid.uuid4().hex[:6]}")
    argv, env = _stdio_argv_env(server, secrets, runner_kind, image, cname)
    try:
        proc = popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=env, text=True, bufsize=1)
    except FileNotFoundError:
        raise ProbeError("missing_binary", f"command not found: {server.command}") from None
    except OSError as e:
        raise ProbeError("unreachable", f"cannot start: {e}") from None
    lines: queue.Queue = queue.Queue()
    errbuf: list[str] = []

    def pump_out() -> None:
        try:
            for ln in iter(proc.stdout.readline, ""):
                lines.put(ln)
        except Exception:  # noqa: BLE001
            pass
        lines.put(None)

    def pump_err() -> None:
        try:
            for ln in iter(proc.stderr.readline, ""):
                errbuf.append(ln)
        except Exception:  # noqa: BLE001
            pass

    for t in (pump_out, pump_err):
        threading.Thread(target=t, daemon=True).start()

    def eof_error() -> ProbeError:
        time.sleep(0.05)
        err = "".join(errbuf).strip()
        try:
            code = proc.poll()
        except Exception:  # noqa: BLE001
            code = None
        if code == 127 or "executable file not found" in err or "no such file or directory" in err.lower() and runner_kind == "docker":
            return ProbeError("missing_binary", f"command not found: {server.command}")
        return ProbeError("protocol", f"server exited{'' if code is None else f' ({code})'}: {err[-200:]}")

    def call(msg: dict) -> dict | None:
        try:
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            raise eof_error() from None
        if "id" not in msg:
            return None
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise ProbeError("timeout", "no answer before the deadline")
            try:
                ln = lines.get(timeout=left)
            except queue.Empty:
                raise ProbeError("timeout", "no answer before the deadline") from None
            if ln is None:
                raise eof_error()
            try:
                resp = json.loads(ln)
            except ValueError:
                continue  # banner or log noise on stdout
            if isinstance(resp, dict) and resp.get("id") == msg["id"]:
                return resp

    try:
        _handshake(call, info)
    finally:
        _kill(proc, runner_kind, cname)


# ---------------------------------------------------------------- http / sse

def _headers(server: Any, secrets: Mapping[str, str]) -> dict[str, str]:
    h = dict(server.headers)
    h.update({k: secrets[v] for k, v in server.secret_headers.items()})
    return h


def _net_error(e: BaseException) -> ProbeError:
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (401, 403):
            return ProbeError("auth", f"HTTP {e.code}")
        return ProbeError("protocol", f"HTTP {e.code}")
    reason = getattr(e, "reason", e)
    if isinstance(e, TimeoutError) or isinstance(reason, TimeoutError) or "timed out" in str(reason):
        return ProbeError("timeout", "request timed out")
    return ProbeError("unreachable", f"cannot connect: {reason}")


def _first_data(resp: Any) -> str | None:
    for raw in iter(resp.readline, b""):
        ln = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else str(raw).strip()
        if ln.startswith("data:"):
            return ln[5:].strip()
    return None


def _probe_http(server: Any, secrets: Mapping[str, str], deadline: float, urlopen: Callable,
                info: ProbeResult) -> None:
    base = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            **_headers(server, secrets)}
    session: list[str] = []

    def call(msg: dict) -> dict | None:
        left = deadline - time.monotonic()
        if left <= 0:
            raise ProbeError("timeout", "no answer before the deadline")
        h = dict(base)
        if session:
            h["Mcp-Session-Id"] = session[0]
        req = urllib.request.Request(server.url, data=json.dumps(msg).encode(), headers=h, method="POST")
        try:
            with urlopen(req, timeout=left) as resp:
                sid = resp.headers.get("Mcp-Session-Id") if resp.headers else None
                if sid and not session:
                    session.append(sid)
                if "id" not in msg:
                    return None
                ctype = (resp.headers.get("Content-Type") or "") if resp.headers else ""
                if "text/event-stream" in ctype:
                    body = _first_data(resp)
                else:
                    body = resp.read().decode("utf-8", "replace")
        except ProbeError:
            raise
        except (urllib.error.URLError, OSError) as e:
            raise _net_error(e) from None
        try:
            return json.loads(body or "")
        except ValueError:
            raise ProbeError("protocol", "response is not JSON") from None

    _handshake(call, info)


def _probe_sse(server: Any, secrets: Mapping[str, str], deadline: float, urlopen: Callable,
               info: ProbeResult) -> None:
    h = {"Accept": "text/event-stream", **_headers(server, secrets)}
    req = urllib.request.Request(server.url, headers=h, method="GET")
    try:
        with urlopen(req, timeout=max(deadline - time.monotonic(), 0.1)) as resp:
            if getattr(resp, "status", 200) != 200:
                raise ProbeError("protocol", f"HTTP {resp.status}")
            if not resp.readline():
                raise ProbeError("protocol", "stream closed before the first event")
    except ProbeError:
        raise
    except (urllib.error.URLError, OSError) as e:
        raise _net_error(e) from None
    info.error = "legacy sse: tools not listed"


# ---------------------------------------------------------------- entry point

def probe(server: Any, *, secrets: Mapping[str, str], runner_kind: str, image: str,
          timeout_s: float = 30, slow_ms: int = 3000,
          popen: Callable = subprocess.Popen, urlopen: Callable = urllib.request.urlopen) -> ProbeResult:
    info = ProbeResult(server=server.name, checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    t0 = time.monotonic()
    try:
        missing = _missing_env(server, secrets)
        if missing:
            raise ProbeError("missing_env", f"secret variable {missing} is not set")
        deadline = t0 + timeout_s
        if server.transport == "stdio":
            _probe_stdio(server, secrets, runner_kind, image, deadline, popen, info)
        elif server.transport == "http":
            _probe_http(server, secrets, deadline, urlopen, info)
        elif server.transport == "sse":
            _probe_sse(server, secrets, deadline, urlopen, info)
        else:
            raise ProbeError("protocol", f"unknown transport {server.transport!r}")
        info.status = "ok"
    except ProbeError as e:
        info.status, info.error_kind, info.error = "down", e.kind, _scrub(e.msg, secrets)
        info.tools = []
    except Exception as e:  # noqa: BLE001
        info.status, info.error_kind, info.error = "down", "protocol", _scrub(f"{type(e).__name__}: {e}", secrets)
        info.tools = []
    info.latency_ms = int((time.monotonic() - t0) * 1000)
    if info.status == "ok" and info.latency_ms > slow_ms:
        info.status = "slow"
    info.error = _scrub(info.error, secrets)
    return info
