"""`koi models` and the dashboard Models panel (T-076)."""

import json

import pytest

from koi.board import Board
from koi import cli, config as config_mod, modelstats, ops, projects, settings
from koi.store import Store
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)


def seed(store, role="programmer", model="haiku", good=6, bad=0, complexity="small", risk="normal"):
    for i in range(good + bad):
        rid = store.add_run("T-1", role, model, complexity=complexity, risk=risk, model_reason="why not")
        store.db.execute("UPDATE runs SET quality=?, cost_usd=? WHERE id=?", (1 if i < good else 0, 0.5, rid))
    store.db.commit()


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def test_models_empty(proj, capsys):
    assert cli.main(["models"]) == 0
    assert "No data yet" in capsys.readouterr().out
    assert cli.main(["models", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    out.pop("overhead")
    assert out.pop("damage") == {"tickets": [], "models": {}}
    assert out.pop("quality_bias") == {"bias": "quality", "days": 30, "rows": [], "total_week_delta": 0}
    assert out == {"rows": [], "picks": [], "learning": True, "min_samples": 5,
                   "effort": {"rows": [], "suggestions": []}}


def test_models_populated_text_and_json(proj, capsys):
    store = Store(proj.db_path)
    seed(store, model="haiku", good=6)
    seed(store, model="sonnet", good=6)
    seed(store, role="tester", model="haiku", good=1, complexity="medium")
    assert cli.main(["models", "--role", "programmer"]) == 0
    out = capsys.readouterr().out
    row = next(ln.split() for ln in out.splitlines() if ln.startswith("programmer  claude  haiku"))
    assert row[5:8] == ["6", "6", "100%"] and "PICKS NOW" in out
    assert "tester" not in out
    cli.main(["models", "--json"])
    d = json.loads(capsys.readouterr().out)
    pick = next(p for p in d["picks"] if p["role"] == "programmer")
    assert pick["model"] == "haiku" and pick["reason"].startswith("learned:")
    tp = next(p for p in d["picks"] if p["role"] == "tester")
    assert tp["reason"].startswith("default routing: too few samples")
    row = next(r for r in d["rows"] if r["role"] == "tester")
    assert row["judged"] == 1 and row["total"] == 1


def test_unjudged_runs_listed_without_scores(proj):
    store = Store(proj.db_path)
    store.add_run("T-1", "programmer", "haiku")
    rep = modelstats.report(store, proj)
    assert rep["rows"][0]["judged"] == 0 and rep["rows"][0]["total"] == 1 and rep["rows"][0]["success_rate"] is None
    assert rep["picks"] == []


def test_show_prints_model_reason(proj, capsys):
    t = Board(proj.board_dir).create("Thing")
    Store(proj.db_path).add_run(t.id, "programmer", "haiku", model_reason="default routing: x")
    assert cli.main(["show", t.id, "--full"]) == 0
    assert "(last run haiku: default routing: x)" in capsys.readouterr().out


def test_web_models_endpoint(web, home):  # noqa: F811
    status, text = call(web + "/api/projects/webby/models")
    assert status == 200 and json.loads(text)["rows"] == []
    cfg = config_mod.load("webby")
    seed(Store(cfg.db_path), good=6)
    d = json.loads(call(web + "/api/projects/webby/models")[1])
    assert d["rows"][0]["judged"] == 6 and d["picks"]
    assert d["min_samples"] == config_mod.load("webby").models.learning.min_samples
    assert call(web + "/api/projects/nope/models")[0] == 404


def test_web_run_rows_have_model_reason(web):
    cfg = config_mod.load("webby")
    seed(Store(cfg.db_path), good=1)
    d = json.loads(call(web + "/api/projects/webby")[1])
    assert d["runs"][0]["model_reason"] == "why not"


def test_quality_bias_section(proj, capsys):
    store = Store(proj.db_path)
    seed(store, model="haiku", good=6, complexity="medium")
    seed(store, role="reviewer", model="opus", good=3, complexity="medium")
    store.db.execute("UPDATE runs SET status='finished'")  # running ones have no cost yet
    store.db.commit()
    assert cli.main(["models"]) == 0
    out = capsys.readouterr().out
    assert "QUALITY BIAS: QUALITY (MODELS.QUALITY_BIAS)" in out.upper() and "EST. $/WEEK" in out
    assert "Expected change: unknown per week" in out and "unknown: a model has no run" in out
    assert cli.main(["models", "--role", "reviewer", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["quality_bias"]["rows"]
    assert [(r["role"], r["before"], r["after"]) for r in rows] == [("reviewer", "sonnet", "opus")]
    settings.set_value("project", "demo", "models.quality_bias", "cost")
    cli.main(["models"])
    assert "cheapest good-enough models (no change)" in capsys.readouterr().out
