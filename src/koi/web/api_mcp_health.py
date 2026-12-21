"""Dashboard MCP health API (T-370): status dots, last error and "Test now". Never returns env or header values."""

from __future__ import annotations

from http import HTTPStatus
from koi import mcp_health, mcp_health_cli
from koi.store import Store
from koi.web import common
from koi.web.common import ApiError

_FIELDS = ("status", "latency_ms", "tools", "server_name", "server_version", "checked_at", "error_kind", "error")


def _project(project):
    if not isinstance(project, str) or not project:
        raise ApiError(HTTPStatus.BAD_REQUEST, "project is required: health is kept per project")
    return common.load_project(project)


def _names(cfg) -> list[str]:
    try:
        return list(cfg.mcp.parsed())
    except Exception:
        return []


def mcp_health_view(project) -> dict:
    cfg = _project(project)
    store = Store(cfg.db_path)
    data = mcp_health.load(store)
    asked = set(mcp_health._get(store, mcp_health.REQ_KEY, []))
    out = {}
    for name in dict.fromkeys([*_names(cfg), *data]):
        e = data.get(name) if isinstance(data.get(name), dict) else None
        d = {k: (e or {}).get(k) for k in _FIELDS}
        if not isinstance(d["tools"], (int, float)):
            d["tools"] = len(d["tools"]) if isinstance(d["tools"], list) else None
        d.update(colour=mcp_health.colour(e), hint=mcp_health_cli.HINTS.get(d["error_kind"] or "", ""),
                 requested=name in asked)
        out[name] = d
    return {"servers": out}


def mcp_test_request(project, name: str) -> dict:
    cfg = _project(project)
    if name not in _names(cfg):
        raise ApiError(HTTPStatus.NOT_FOUND, f"no such MCP server: {name}")
    mcp_health.request_test(Store(cfg.db_path), name)
    out = {"ok": True, "requested": name}
    if not common.read_state().get("supervisor", {}).get("running"):
        out["warning"] = f"koi is not running: use `koi mcp test {name}`"
    return out
