"""`koi run mcp`, the health in `koi get mcp`, the check after add (T-367). mcp_probe.probe is patched: no Docker, no network."""
import pytest

from koi import cli, mcp_probe, projects


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    calls = []

    def fake(server, **kw):
        calls.append((server.name, kw["secrets"]))
        st = "down" if server.name == "gh" else "ok"
        return mcp_probe.ProbeResult(server=server.name, status=st, latency_ms=412, tools=["x"] * 7,
                                     checked_at="2026-01-01T00:00:00+00:00",
                                     **({"error_kind": "auth", "error": "HTTP 401"} if st == "down" else {}))
    monkeypatch.setattr(mcp_probe, "probe", fake)
    return calls


def run(*argv):
    try:
        return cli.main([*argv, "-p", "demo"])
    except SystemExit as e:
        return e.code


def test_add_probes_then_test_status(proj, capsys, monkeypatch):
    monkeypatch.setenv("GH_PAT", "s3cr3t-value")
    assert run("create", "mcp", "docs", "--url", "https://x.example/mcp") == 0
    assert "docs  ok  412ms  7 tools" in capsys.readouterr().out
    assert run("create", "mcp", "gh", "--url", "https://y.example/mcp", "--secret-header", "Authorization=GH_PAT",
               "--secret-from-env", "GH_PAT") == 0
    out = capsys.readouterr()
    assert "gh  down  auth: HTTP 401 (fix: check the token)" in out.out
    assert "s3cr3t-value" not in out.out + out.err
    assert run("run", "mcp") == 1
    assert run("run", "mcp", "docs") == 0
    assert run("run", "mcp", "nope") == 1
    capsys.readouterr()
    assert cli.main(["get", "mcp", "-p", "demo"]) == 0
    out = capsys.readouterr().out
    assert "docs" in out and "ok" in out and "auth: HTTP 401" in out and "s3cr3t-value" not in out


def test_no_test_flag_and_never_checked(proj, capsys):
    assert run("create", "mcp", "docs", "--url", "https://x.example/mcp", "--no-test") == 0
    assert proj == []
    capsys.readouterr()
    assert cli.main(["get", "mcp", "-p", "demo"]) == 0
    assert "unchecked" in capsys.readouterr().out
