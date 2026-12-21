"""`koi mcp import` (T-193): parsing personal configs and copying only the picked servers."""
import json
import re
import stat
from pathlib import Path

import pytest
import yaml

from koi import cli, mcp_import, paths, projects


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return pdir.name


@pytest.fixture
def home():
    """The hermetic tmp HOME of the test session (koi's own files live under ~/.koi there)."""
    return Path.home()


def run(*argv):
    try:
        return cli.main(["mcp", *argv])
    except SystemExit as e:
        return e.code


def machine():
    d = yaml.safe_load(paths.global_config().read_text()) or {}
    return d.get("defaults", {}).get("mcp", {}).get("servers", {})


def fill(home, repo):
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "Files": {"command": "npx", "args": ["-y", "fs"], "env": {"API_TOKEN": "tok-123", "MODE": "ro"}},
        "docs": {"type": "http", "url": "https://x.example/mcp", "headers": {"Authorization": "Bearer abc", "X-A": "1"}}}}))
    (home / ".claude").mkdir()
    (home / ".claude" / "settings.json").write_text(json.dumps({"mcpServers": {"other": {"command": "foo"}}}))
    (home / ".claude.json").write_text(json.dumps({"projects": {str(repo): {"mcpServers": {"pj": {"command": "bar"}}}}}))
    (home / ".codex").mkdir()
    (home / ".codex" / "config.toml").write_text('[mcp_servers.cx]\ncommand = "codex-mcp"\nargs = ["a"]\n')


def test_discover_secrets_become_names(home, repo):
    fill(home, repo)
    found, notes = mcp_import.discover(repo, home)
    by = {c["name"]: c for c in found}
    assert set(by) == {"files", "docs", "other", "pj", "cx"} and notes == []
    f = by["files"]["server"]
    assert f["secret_env"] == ["API_TOKEN"] and f["env"] == {"MODE": "ro"} and f["enabled"] is False
    assert by["files"]["secrets"] == {"API_TOKEN": "tok-123"}
    d = by["docs"]["server"]
    assert d["secret_headers"] == {"Authorization": "DOCS_AUTHORIZATION"} and d["headers"] == {"X-A": "1"}
    assert by["docs"]["secrets"] == {"DOCS_AUTHORIZATION": "Bearer abc"}
    assert "tok-123" not in json.dumps([c["server"] for c in found]) and "abc" not in json.dumps([c["server"] for c in found])


def test_invalid_and_missing_files_are_skipped_with_note(home, repo):
    (repo / ".mcp.json").write_text("{not json")
    (home / ".codex").mkdir()
    (home / ".codex" / "config.toml").write_text("[mcp_servers.bad]\nargs = []\n[mcp_servers.ok]\ncommand='x'\n")
    found, notes = mcp_import.discover(repo, home)
    assert [c["name"] for c in found] == ["ok"]
    assert any(".mcp.json" in n for n in notes) and any("bad" in n for n in notes)


def test_import_only_picked_disabled_unassigned(proj, home, repo, capsys):
    fill(home, repo)
    assert run("import", "docs", "--store-secrets") == 0
    m = machine()
    assert set(m) == {"docs"} and m["docs"]["enabled"] is False
    assert m["docs"]["secret_headers"] == {"Authorization": "DOCS_AUTHORIZATION"}
    assert "Bearer abc" not in paths.global_config().read_text()
    out = capsys.readouterr()
    assert "Bearer abc" not in out.out + out.err
    wf = yaml.safe_load(paths.project_config("demo").read_text()).get("workflow")
    assert "docs" not in json.dumps(wf)


def test_secret_value_needs_confirmation(proj, home, repo, capsys):
    fill(home, repo)
    assert run("import", "files") == 0  # non-interactive, no --store-secrets
    assert "tok-123" not in paths.global_config().read_text()
    err = capsys.readouterr().err
    assert "not copied" in err
    from koi import settings
    p = settings.file_for("secret_shared", None)
    assert not p.exists() or "tok-123" not in p.read_text()


def test_store_secrets_writes_env_mode_600(proj, home, repo):
    fill(home, repo)
    assert run("import", "files", "--store-secrets") == 0
    from koi import settings
    p = settings.file_for("secret_shared", None)
    assert "API_TOKEN=tok-123" in p.read_text()
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert "tok-123" not in paths.global_config().read_text()


def test_unknown_name_and_existing_name(proj, home, repo, capsys):
    fill(home, repo)
    assert run("import", "nope") == 1
    assert run("import", "cx") == 0
    capsys.readouterr()
    assert run("import", "cx") == 0
    assert "already defined" in capsys.readouterr().out
    assert list(machine()) == ["cx"]


def test_project_scope_and_from_file(proj, home, repo, tmp_path):
    other = tmp_path / "x.json"
    other.write_text(json.dumps({"mcpServers": {"zed": {"command": "z"}}}))
    assert run("import", "zed", "--from", str(other), "-p", "demo") == 0
    assert yaml.safe_load(paths.project_config("demo").read_text())["mcp"]["servers"]["zed"]["enabled"] is False
    assert not paths.global_config().exists()


def test_nothing_found_or_listing_only(proj, home, capsys):
    assert run("import") == 0
    assert "no MCP servers found" in capsys.readouterr().out


def test_runs_never_import_it():
    src = Path(__file__).resolve().parents[1] / "src" / "koi"
    for f in src.rglob("*.py"):
        if f.name in ("mcp_import.py", "mcp_cli.py", "mcp_import_cli.py"):
            continue
        assert "mcp_import" not in f.read_text(), f


def test_same_secret_name_different_values_skips_second(proj, home, repo, capsys):
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "a": {"command": "x", "env": {"API_TOKEN": "one"}},
        "b": {"command": "y", "env": {"API_TOKEN": "two"}}}}))
    assert run("import", "a", "b", "--store-secrets") == 0
    err = capsys.readouterr().err
    assert "skipped b" in err and "API_TOKEN" in err
    assert list(machine()) == ["a"]
    from koi import settings
    assert "API_TOKEN=one" in settings.file_for("secret_shared", None).read_text()


def test_inline_secrets_in_args_or_url_are_refused(home, repo, capsys):
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "a1": {"command": "x", "args": ["--token=abc123"]},
        "a2": {"command": "x", "args": ["--api-key", "abc123"]},
        "h1": {"command": "x", "args": ["mcp-remote", "https://x.example/m", "--header", "Authorization: Bearer hdr777"]},
        "h2": {"command": "x", "args": ["--header=Authorization: Bearer hdr888"]},
        "h3": {"command": "x", "args": ["--header", "Authorization: ${AUTH}"]},
        "u1": {"url": "https://h.example/mcp?api_key=zzz"},
        "u2": {"url": "https://user:pw@h.example/mcp"},
        "ok": {"command": "x", "args": ["--token=${TOK}", "--port=1"]}}}))
    found, notes = mcp_import.discover(repo, home)
    assert [c["name"] for c in found] == ["h3", "ok"]
    assert len(notes) == 6
    assert not any(s in " ".join(notes) for s in ("abc123", "zzz", "pw@", "hdr777", "hdr888"))


def test_more_inline_secret_forms(home, repo):
    bad = {
        "e1": ["--env=API_TOKEN=abc123"],
        "e2": ["https://x/mcp?api_key=zzz123"],
        "e3": ["--url=https://x/mcp?token=zzz123"],
        "e4": ["https://u:pw9@host/mcp"],
        "e5": ["-H", "Authorization:", "Bearer x1y2"],
        "e6": ["--header=Authorization: Bearer x1y2"],
    }
    good = {
        "g1": ["--token=${TOK}"], "g2": ["--env=API_TOKEN=$TOK"],
        "g3": ["--max-tokens", "100"], "g4": ["https://x/mcp"],
    }
    servers = {k: {"command": "x", "args": v} for k, v in {**bad, **good}.items()}
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": servers}))
    found, notes = mcp_import.discover(repo, home)
    assert sorted(c["name"] for c in found) == sorted(good)
    assert len(notes) == len(bad)
    assert not any(s in " ".join(notes) for s in ("abc123", "zzz123", "pw9", "x1y2"))
