"""`koi jobs list|run` (T-166)."""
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
    assert cli.main(["jobs", "list"]) == 0
    out = capsys.readouterr().out
    assert "tidy" in out and "never" in out and "next run" in out
    assert cli.main(["jobs", "run", "tidy"]) == 0
    assert "tidied" in capsys.readouterr().out
    assert cli.main(["jobs", "list"]) == 0
    assert "tidied" in capsys.readouterr().out


def test_run_errors(proj, capsys):
    assert cli.main(["jobs", "run", "nope"]) == 1
    assert "unknown" in capsys.readouterr().err
    assert cli.main(["jobs", "run"]) == 2
    assert cli.main(["jobs", "run", "boom"]) == 1
    assert capsys.readouterr().err


def test_list_json_and_show(proj, capsys):
    import json
    assert cli.main(["jobs", "list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {"tidy", "boom"} <= {r["name"] for r in rows} and all("chip" in r for r in rows)
    assert cli.main(["jobs", "run", "tidy"]) == 0
    capsys.readouterr()
    assert cli.main(["jobs", "show", "tidy"]) == 0
    out = capsys.readouterr().out
    assert "chip:" in out and "history:" in out and "tidied" in out
    assert cli.main(["jobs", "show", "nope"]) == 1
    assert cli.main(["jobs", "show"]) == 2


def test_list_shows_off_reason(proj, capsys):
    proj.jobs.disabled = ["tidy"]
    assert cli.main(["jobs", "list"]) == 0
    assert "off" in capsys.readouterr().out
