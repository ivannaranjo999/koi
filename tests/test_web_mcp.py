"""Dashboard MCP API (T-194): list, create, edit, enable, assign, remove; secrets are write-only."""
import json
import stat
import urllib.error
import urllib.request

import yaml

from koi import paths, projects
from test_supervisor_web import call, home, make_repo, web  # noqa: F401  (fixtures)

SENTINEL = "sk-SENTINEL-9f3a7c"


def api(web, method, path, body=None, token="tok"):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Koi-Token"] = token
    req = urllib.request.Request(web + path, data=None if body is None else json.dumps(body).encode(),
                                 headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def j(web, method, path, body=None):
    st, text = api(web, method, path, body)
    assert SENTINEL not in text
    return st, json.loads(text)


FS = {"name": "fs", "command": "npx", "args": ["-y", "srv"], "description": "files"}


def test_requires_token(web):
    assert api(web, "GET", "/api/mcp", token=None)[0] in (200, 403)  # GET is open like other reads
    assert api(web, "POST", "/api/mcp", FS, token=None)[0] == 403
    assert api(web, "DELETE", "/api/mcp/fs", token=None)[0] == 403


def test_create_list_edit_enable_remove_machine_wide(web):
    assert j(web, "GET", "/api/mcp")[1]["servers"] == []
    st, d = j(web, "POST", "/api/mcp", FS)
    assert st == 200 and d["servers"][0]["name"] == "fs" and d["servers"][0]["enabled"]
    assert j(web, "POST", "/api/mcp", FS)[0] == 409
    st, d = j(web, "PUT", "/api/mcp/fs", {"description": "more", "args": ["a"]})
    assert st == 200 and d["servers"][0]["description"] == "more" and d["servers"][0]["args"] == ["a"]
    st, d = j(web, "POST", "/api/mcp/fs/disable", {})
    assert d["servers"][0]["enabled"] is False
    assert j(web, "POST", "/api/mcp/fs/enable", {})[1]["servers"][0]["enabled"] is True
    assert j(web, "POST", "/api/mcp/nope/enable", {})[0] == 404
    assert j(web, "DELETE", "/api/mcp/fs")[1]["servers"] == []
    assert j(web, "DELETE", "/api/mcp/fs")[0] == 404


def test_validation_errors_are_400(web):
    st, d = j(web, "POST", "/api/mcp", {"name": "Bad Name", "command": "x"})
    assert st == 400 and "name" in d["error"]
    st, d = j(web, "POST", "/api/mcp", {"name": "x", "transport": "http"})
    assert st == 400 and "url" in d["error"]
    st, d = j(web, "POST", "/api/mcp", {"name": "x", "command": "c", "secret_env": ["GITHUB_TOKEN"]})
    assert st == 400
    assert j(web, "POST", "/api/mcp", {"name": "assign", "command": "c"})[0] == 400
    assert j(web, "POST", "/api/mcp", {"name": "x", "command": "c", "approved_stages": ["a"]})[0] == 400
    assert j(web, "GET", "/api/mcp?project=nope")[0] == 404


def test_project_scope(web):
    assert j(web, "POST", "/api/mcp", {**FS, "name": "glob"})[0] == 200
    st, d = j(web, "POST", "/api/mcp?project=webby", {"name": "web", "url": "https://x.example/mcp"})
    assert st == 200 and d["project"] == "webby"
    cfg = yaml.safe_load(paths.project_config("webby").read_text())
    assert cfg["mcp"]["servers"]["web"]["transport"] == "http"
    names = {s["name"]: s["origin"] for s in j(web, "GET", "/api/mcp?project=webby")[1]["servers"]}
    assert names == {"glob": ["machine-wide"], "web": ["project"]}
    assert [s["name"] for s in j(web, "GET", "/api/mcp")[1]["servers"]] == ["glob"]
    assert j(web, "PUT", "/api/mcp/glob", {"project": "webby", "description": "x"})[0] == 404  # not its own
    # a project can override only the flag of a machine-wide server
    st, d = j(web, "POST", "/api/mcp/glob/disable", {"project": "webby"})
    assert st == 200 and next(s for s in d["servers"] if s["name"] == "glob")["enabled"] is False
    assert j(web, "GET", "/api/mcp")[1]["servers"][0]["enabled"] is True
    assert j(web, "DELETE", "/api/mcp/web?project=webby")[0] == 200


def test_secrets_write_only(web):
    body = {"name": "gh", "command": "x", "secret_env": ["GH_MCP_KEY"], "secrets": {"GH_MCP_KEY": SENTINEL}}
    st, d = j(web, "POST", "/api/mcp?project=webby", body)
    assert st == 200
    assert d["servers"][0]["secret_env"] == [{"name": "GH_MCP_KEY", "set": True}]
    env = paths.project_env("webby")
    assert SENTINEL in env.read_text() and stat.S_IMODE(env.stat().st_mode) == 0o600
    assert SENTINEL not in paths.project_config("webby").read_text()
    assert SENTINEL not in api(web, "GET", "/api/mcp?project=webby")[1]
    # machine-wide secret goes to secrets.env
    st, d = j(web, "POST", "/api/mcp", {"name": "h", "url": "https://h.example", "secret_headers": {"Authorization": "H_KEY"},
                                        "secrets": {"H_KEY": SENTINEL}})
    assert st == 200 and d["servers"][0]["secret_headers"] == [{"header": "Authorization", "name": "H_KEY", "set": True}]
    assert SENTINEL in paths.secrets_env().read_text()
    # undeclared secret name: refused, value not echoed
    st, d = j(web, "PUT", "/api/mcp/gh?project=webby", {"secrets": {"OTHER": SENTINEL}})
    assert st == 400
    # an unset secret reports set: false
    st, d = j(web, "POST", "/api/mcp", {"name": "u", "command": "x", "secret_env": ["U_KEY"]})
    assert next(s for s in d["servers"] if s["name"] == "u")["secret_env"] == [{"name": "U_KEY", "set": False}]
    # errors never echo a value, even one placed in a bad field
    st, text = api(web, "POST", "/api/mcp", {"name": "Bad " + SENTINEL, "command": "x", "secrets": {"K": SENTINEL}})
    assert st == 400 and SENTINEL not in text
    st, text = api(web, "POST", "/api/mcp", {"name": "z", "command": "x", "secrets": "oops"})
    assert st == 400 and SENTINEL not in text


def stage_servers(web, stage):
    d = j(web, "GET", "/api/mcp?project=webby")[1]
    return next(s for s in d["stages"] if s["id"] == stage)["servers"]


def test_assign_and_remove_guard(web):
    j(web, "POST", "/api/mcp", FS)
    st, d = j(web, "PUT", "/api/mcp/assign", {"project": "webby", "stage": "in_progress",
                                              "servers": ["fs"]})
    assert st == 200 and d["changed"]
    assert stage_servers(web, "in_progress") == [{"server": "fs", "allow": [], "deny": []}]
    st, d = j(web, "PUT", "/api/mcp/assign", {"project": "webby", "stage": "in_progress",
                                              "servers": [{"server": "fs", "allow": ["read"], "deny": ["write"]}]})
    assert st == 200 and stage_servers(web, "in_progress")[0]["allow"] == ["read"]
    assert j(web, "DELETE", "/api/mcp/fs")[0] == 409  # still assigned
    assert j(web, "PUT", "/api/mcp/assign", {"project": "webby", "stage": "in_progress", "servers": []})[0] == 200
    assert stage_servers(web, "in_progress") == []
    assert j(web, "DELETE", "/api/mcp/fs")[0] == 200
    # bad requests
    assert j(web, "PUT", "/api/mcp/assign", {"stage": "in_progress", "servers": []})[0] == 400
    assert j(web, "PUT", "/api/mcp/assign", {"project": "webby", "stage": "nope", "servers": []})[0] == 400
    assert j(web, "PUT", "/api/mcp/assign", {"project": "webby", "stage": "in_progress", "servers": ["ghost"]})[0] == 400
    assert j(web, "PUT", "/api/mcp/assign", {"project": "nope", "stage": "x", "servers": []})[0] == 404
    assert j(web, "POST", "/api/mcp/assign", {})[0] == 405


def test_approval_gate(web):
    j(web, "POST", "/api/mcp", {**FS, "name": "danger", "writes_outside_repo": True})
    body = {"project": "webby", "stage": "in_progress", "servers": ["danger"]}
    before = paths.project_config("webby").read_text()
    st, d = j(web, "PUT", "/api/mcp/assign", body)
    assert st == 403 and "approve" in d["error"]
    st, d = j(web, "PUT", "/api/mcp/assign", {**body, "approve": "yes"})
    assert st == 403  # only a literal true counts
    assert paths.project_config("webby").read_text() == before
    st, d = j(web, "PUT", "/api/mcp/assign", {**body, "approve": True})
    assert st == 200 and d["approved"] == ["danger"]
    s = next(x for x in d["servers"] if x["name"] == "danger")
    assert s["approved_stages"] == ["in_progress"]
    # approved already: no flag needed again; another stage still needs it
    assert j(web, "PUT", "/api/mcp/assign", body)[0] == 200
    assert j(web, "PUT", "/api/mcp/assign", {**body, "stage": "review"})[0] == 403
    # approval cannot be smuggled in through create/edit
    assert j(web, "PUT", "/api/mcp/danger", {"approved_stages": ["review"]})[0] == 400
