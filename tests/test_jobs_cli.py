"""`koi get jobs`, `koi describe job` and `koi run job` (T-166)."""
import pytest

from koi import cli, config as config_mod, jobs, projects


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    saved = dict(jobs.REGISTRY)
    jobs.REGISTRY.clear()
    jobs.register(jobs.Job("tidy", "Tidy", "every", lambda e, d: "tidied", every_hours=2))
    jobs.register(jobs.Job("boom", "Boom", "every", lambda e, d: 1 / 0, every_hours=2))
    yield config_mod.load(pdir.name)
    jobs.REGISTRY.clear()
    jobs.REGISTRY.update(saved)


def test_list_and_run(proj, capsys):
    assert cli.main(["get", "jobs"]) == 0
    out = capsys.readouterr().out
    assert "tidy" in out and "never" in out and "NEXT" in out
    assert cli.main(["run", "job", "tidy"]) == 0
    assert "tidied" in capsys.readouterr().out
    assert cli.main(["describe", "job", "tidy"]) == 0
    assert "tidied" in capsys.readouterr().out


def test_run_errors(proj, capsys):
    assert cli.main(["run", "job", "nope"]) == 1
    assert "unknown" in capsys.readouterr().err
    assert cli.main(["run", "job"]) == 2
    assert cli.main(["run", "job", "boom"]) == 1
    assert capsys.readouterr().err


def test_list_json_and_show(proj, capsys):
    import json
    assert cli.main(["get", "jobs", "-o", "json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {"tidy", "boom"} <= {r["name"] for r in rows} and all("chip" in r for r in rows)
    assert cli.main(["run", "job", "tidy"]) == 0
    capsys.readouterr()
    assert cli.main(["describe", "job", "tidy"]) == 0
    out = capsys.readouterr().out
    assert "Status:" in out and "HISTORY" in out and "tidied" in out
    assert cli.main(["describe", "job", "nope"]) == 1
    with pytest.raises(SystemExit) as e:
        cli.main(["describe", "job"])
    assert e.value.code == 2


def test_list_shows_off_reason(proj, capsys):
    proj.jobs.disabled = ["tidy"]
    assert cli.main(["get", "jobs"]) == 0
    assert "off" in capsys.readouterr().out


def test_list_is_short_and_show_has_the_long_text(proj, capsys, monkeypatch):
    from koi import textfmt
    assert cli.main(["run", "job", "boom"]) == 1
    for columns in (80, 120):
        monkeypatch.setattr(textfmt, "width", lambda: columns)
        capsys.readouterr()
        assert cli.main(["get", "jobs"]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert ("WHAT" in lines[0]) == (columns == 120) and max(map(len, lines)) <= columns
        assert any(ln.split()[:3] == ["boom", "x", "failed"] for ln in lines)
        assert any(ln.split()[:3] == ["fallback_tool", ".", "off"] for ln in lines)
        assert not any("fallback_tool is" in ln or "no fallback_tool" in ln for ln in lines)  # setting names are in `describe job` only
    assert cli.main(["describe", "job", "boom"]) == 0
    assert "division by zero" in capsys.readouterr().out
    assert cli.main(["describe", "job", "fallback_tool"]) == 0
    assert "no fallback_tool" in capsys.readouterr().out
