"""Latest MCP probe result per server, kept in the project Store (state key `mcp_health`).

No engine imports. The engine, doctor and CLI all call `record`; whoever notifies calls `take_notices`.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from koi import mcp_probe

KEY = "mcp_health"
REQ_KEY = "mcp_test_requests"


def _get(store, key: str, default: Any) -> Any:
    try:
        v = json.loads(store.get(key) or "")
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def load(store) -> dict:
    return _get(store, KEY, {})


def record(store, result: mcp_probe.ProbeResult) -> str | None:
    """Save a result; returns "down"/"recovered" on a transition (also queued as a pending notice)."""
    data = load(store)
    old = data.get(result.server) or {}
    was_down = bool(old.get("notified_down"))
    is_down = result.status == "down"
    entry = {**result.to_dict(), "notified_down": False, "pending_notice": old.get("pending_notice")}
    notice = None
    if is_down and not was_down and old.get("status") in ("ok", "slow"):
        notice = "down"
    elif not is_down and was_down:
        notice = "recovered"
    entry["notified_down"] = (was_down or notice == "down") and notice != "recovered"
    if notice == "recovered" and old.get("pending_notice") == "down":
        # The down notice was never taken: down and recovered cancel out.
        entry["pending_notice"], notice = None, None
    if notice:
        entry["pending_notice"] = notice
        store.event("mcp_health", f"{result.server}: {notice}" + (f" ({result.error_kind})" if is_down else ""))
    data[result.server] = entry
    store.set(KEY, json.dumps(data))
    return notice


def take_notices(store) -> list[tuple[str, str, dict]]:
    data, out = load(store), []
    for name, e in data.items():
        if e.get("pending_notice"):
            out.append((name, e["pending_notice"], dict(e)))
            e["pending_notice"] = None
    if out:
        store.set(KEY, json.dumps(data))
    return out


def fresh(entry: dict | None, cache_s: int, now: datetime | None = None) -> bool:
    if not entry or not entry.get("checked_at"):
        return False
    try:
        t = datetime.fromisoformat(entry["checked_at"])
    except ValueError:
        return False
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - t).total_seconds() < cache_s


def colour(entry: dict | None) -> str:
    return {"ok": "green", "slow": "amber", "down": "red"}.get((entry or {}).get("status"), "grey")


def probe_server(cfg, name: str, **kw) -> mcp_probe.ProbeResult:
    servers = cfg.mcp.parsed()
    if name not in servers:
        raise ValueError(f"unknown MCP server {name!r}")
    s = servers[name]
    secrets = {n: v for n in [*s.secret_env, *s.secret_headers.values()] if (v := cfg.secret(n))}
    return mcp_probe.probe(s, secrets=secrets, runner_kind=cfg.runner.kind, image=cfg.runner.image,
                           timeout_s=cfg.mcp.health_timeout_s, slow_ms=cfg.mcp.health_slow_ms, **kw)


def request_test(store, name: str) -> None:
    reqs = _get(store, REQ_KEY, [])
    if name not in reqs:
        store.set(REQ_KEY, json.dumps([*reqs, name]))


def take_requests(store) -> list[str]:
    reqs = _get(store, REQ_KEY, [])
    if reqs:
        store.set(REQ_KEY, None)
    return reqs
