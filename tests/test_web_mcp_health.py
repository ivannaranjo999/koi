"""Dashboard MCP health API (T-370)."""
import json

from koi import config as config_mod, mcp_health
from koi.store import Store
from test_supervisor_web import home, make_repo, web  # noqa: F401  (fixtures)
from test_web_mcp import SENTINEL, api, j
from koi.web import common


def _project(web):
    st, d = j(web, "GET", "/api/overview")
    return d["projects"][0]["name"]


def _cfg(name):
    return config_mod.load(name)


def test_health_and_test_request(web):
    name = _project(web)
    st, d = j(web, "POST", "/api/mcp", {"name": "fs", "command": "npx", "args": ["x"], "project": name,
                                        "secret_env": ["TOKEN_X"]})
    assert st == 200, d
    st, d = j(web, "POST", "/api/mcp", {"name": "never", "command": "npx", "project": name})
    store = Store(_cfg(name).db_path)
    store.set(mcp_health.KEY, json.dumps({"fs": {"server": "fs", "status": "down", "error_kind": "missing_env",
                                                 "error": "TOKEN_X is not set", "checked_at": "2026-12-21T10:00:00+00:00",
                                                 "tools": ["a", "b"], "latency_ms": 12}}))
    st, d = j(web, "GET", f"/api/mcp/health?project={name}")
    assert st == 200
    assert d["servers"]["fs"]["colour"] == "red" and d["servers"]["fs"]["tools"] == 2
    assert d["servers"]["fs"]["hint"] and d["servers"]["never"]["colour"] == "grey"
    st, d = j(web, "POST", f"/api/mcp/fs/test", {"project": name})
    assert st == 200 and d["requested"] == "fs"
    assert SENTINEL not in json.dumps(d)
    assert mcp_health.take_requests(Store(_cfg(name).db_path)) == ["fs"]
    assert j(web, "POST", "/api/mcp/nope/test", {"project": name})[0] == 404
    assert j(web, "GET", "/api/mcp/health")[0] == 400
    assert api(web, "POST", "/api/mcp/fs/test", {"project": name}, token=None)[0] == 403


def test_health_has_no_secret_values(web, monkeypatch):
    name = _project(web)
    monkeypatch.setenv("TOKEN_X", SENTINEL)
    j(web, "POST", "/api/mcp", {"name": "fs", "command": "npx", "project": name, "secret_env": ["TOKEN_X"],
                                "secrets": {"TOKEN_X": SENTINEL}})
    st, text = api(web, "GET", f"/api/mcp/health?project={name}")
    assert st == 200 and SENTINEL not in text


def test_workflow_view_lists_stage_mcp(web):
    name = _project(web)
    j(web, "POST", "/api/mcp", {"name": "fs", "command": "npx", "project": name})
    st, d = j(web, "PUT", "/api/mcp/assign", {"stage": "backlog", "servers": [{"server": "fs"}], "project": name})
    assert st == 200, d
    st, d = j(web, "GET", f"/api/projects/{name}/workflow")
    assert st == 200
    mcp = next(s for s in d["stages"] if s["id"] == "backlog")["mcp"]
    assert len(mcp) == 1 and (mcp[0] if isinstance(mcp[0], str) else mcp[0]["server"]) == "fs"


def test_test_request_warns_when_koi_not_running(web, monkeypatch):
    name = _project(web)
    j(web, "POST", "/api/mcp", {"name": "fs", "command": "npx", "project": name})
    monkeypatch.setattr(common, "read_state", lambda: {"supervisor": {"running": False}})
    st, d = j(web, "POST", "/api/mcp/fs/test", {"project": name})
    assert st == 200 and "koi mcp test fs" in d["warning"]
    monkeypatch.setattr(common, "read_state", lambda: {"supervisor": {"running": True}})
    st, d = j(web, "POST", "/api/mcp/fs/test", {"project": name})
    assert st == 200 and "warning" not in d


def test_test_request_needs_project(web):
    assert j(web, "POST", "/api/mcp/fs/test", {})[0] == 400
