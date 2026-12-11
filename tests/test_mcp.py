"""MCP registry (T-190): definitions, stage assignment, config generation, settings and workflow integration."""
import pytest
import yaml

from koi import config as config_mod, mcp, paths, settings
from koi.workflow import Stage, default_workflow, parse_workflow, validate

SERVERS = {
    "fs": {"command": "npx", "args": ["-y", "fs-server"], "env": {"MODE": "ro"}, "secret_env": ["FS_TOKEN"]},
    "web": {"transport": "http", "url": "https://x.test/mcp", "headers": {"X-A": "1"},
            "secret_headers": {"Authorization": "WEB_KEY"}},
    "off": {"command": "x", "enabled": False},
    "wr": {"command": "w", "writes_outside_repo": True},
}


def servers():
    return mcp.load_servers(SERVERS)


def stage(sid="in_progress", uses=None):
    return Stage(id=sid, roles=["programmer"], mcp=uses or [])


def test_none_assigned_is_empty():
    assert mcp.build_config(servers(), stage()) == {}
    assert mcp.secret_names(servers(), stage()) == []
    assert mcp.tool_rules(servers(), stage()) == {"allow": [], "deny": []}


def test_only_enabled_and_assigned():
    cfg = mcp.build_config(servers(), stage(uses=["fs", "off", "missing"]))
    assert list(cfg["mcpServers"]) == ["fs"]


def test_secrets_are_references_only():
    st = stage(uses=["fs", "web"])
    cfg = mcp.build_config(servers(), st)
    assert cfg["mcpServers"]["fs"]["env"] == {"MODE": "ro", "FS_TOKEN": "${FS_TOKEN}"}
    assert cfg["mcpServers"]["web"]["headers"] == {"X-A": "1", "Authorization": "${WEB_KEY}"}
    assert cfg["mcpServers"]["web"]["type"] == "http"
    assert mcp.secret_names(servers(), st) == ["FS_TOKEN", "WEB_KEY"]


def test_writes_outside_repo_needs_approval():
    st = stage(uses=["wr"])
    assert mcp.build_config(servers(), st) == {}
    approved = dict(SERVERS, wr={**SERVERS["wr"], "approved_stages": ["in_progress"]})
    assert "wr" in mcp.build_config(mcp.load_servers(approved), st)["mcpServers"]
    assert mcp.build_config(mcp.load_servers(approved), stage("review", ["wr"])) == {}


def test_tool_rules():
    st = stage(uses=["web", {"server": "fs", "allow": ["read", "list"], "deny": ["write"]}])
    assert mcp.tool_rules(servers(), st) == {
        "allow": ["mcp__web", "mcp__fs__read", "mcp__fs__list"], "deny": ["mcp__fs__write"]}


@pytest.mark.parametrize("name,d,msg", [
    ("fs", {}, "needs a command"),
    ("w", {"transport": "http"}, "needs a url"),
    ("w", {"transport": "http", "url": "ftp://x"}, "http://"),
    ("Bad Name", {"command": "x"}, "server name"),
    ("a", {"command": "x", "transport": "ws"}, "transport"),
    ("a", {"command": "x", "bogus": 1}, "unknown keys"),
    ("a", {"command": "x", "secret_env": ["GITHUB_TOKEN"]}, "credentials"),
    ("a", {"command": "x", "secret_env": ["a b"]}, "variable name"),
    ("a", {"command": "x", "enabled": "yes"}, "true or false"),
])
def test_invalid_server(name, d, msg):
    with pytest.raises(ValueError, match=msg):
        mcp.validate_server(name, d)


def test_workflow_mcp_key():
    wf = parse_workflow([{"id": "a", "roles": ["programmer"], "mcp": ["fs", {"server": "web", "deny": ["x"]}]}])
    assert wf.stages[0].mcp[0] == "fs"
    wf.stages.append(Stage(id="done", kind="automatic"))
    assert validate(wf, servers()) == []
    assert any("unknown mcp server 'fs'" in e for e in validate(wf, {}))
    assert validate(wf) == []  # no registry given: names are not checked
    assert default_workflow().stages[0].mcp == []


@pytest.mark.parametrize("bad", ["fs", [3], [{"allow": ["x"]}], [{"server": "a", "x": 1}]])
def test_workflow_mcp_shape_errors(bad):
    with pytest.raises(ValueError, match="mcp"):
        parse_workflow([{"id": "a", "roles": ["programmer"], "mcp": bad}])


def test_setting_registered_and_validated():
    s = settings.find("mcp.servers")
    assert s.type == "map" and s.default == {} and s.scope == "project"
    assert settings.machine_wide_ok(s)
    assert "`mcp.servers`" in settings.markdown()
    assert settings.validate(s, SERVERS) == SERVERS
    with pytest.raises(ValueError, match="needs a command"):
        settings.validate(s, {"x": {}})
    with pytest.raises(ValueError):
        settings.validate(s, ["a"])
    assert settings.parse(s, "{fs: {command: npx}}") == {"fs": {"command": "npx"}}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data))


def test_config_machine_wide_and_project_override(tmp_path):
    _write(paths.global_config(), {"defaults": {"mcp": {"servers": {
        "fs": {"command": "npx"}, "web": {"transport": "http", "url": "https://a.test"}}}}})
    _write(paths.project_config("p"), {"project": {"repo": str(tmp_path)},
                                       "mcp": {"servers": {"fs": {"command": "other"}}}})
    cfg = config_mod.load("p", with_secrets=False)
    srv = cfg.mcp.parsed()
    assert srv["fs"].command == "other" and srv["web"].url == "https://a.test"


def test_config_without_mcp_unchanged(tmp_path):
    _write(paths.project_config("p"), {"project": {"repo": str(tmp_path)}})
    assert config_mod.load("p", with_secrets=False).mcp.parsed() == {}


def test_config_unknown_stage_server_fails(tmp_path):
    _write(paths.project_config("p"), {"project": {"repo": str(tmp_path)},
                                       "workflow": [{"id": "a", "roles": ["programmer"], "mcp": ["nope"]}]})
    with pytest.raises(ValueError, match="unknown mcp server 'nope'"):
        config_mod.load("p", with_secrets=False)
