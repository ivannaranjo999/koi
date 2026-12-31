"""`koi get models` and the dashboard Models panel (T-076)."""

import json

import pytest

from koi.board import Board
from koi import cli, config as config_mod, modelstats, projects, settings, textfmt
from koi.store import Store


def seed(store, role="reviewer", model="haiku", good=6, bad=0, complexity="small", risk="normal"):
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
    assert cli.main(["get", "models"]) == 0
    assert "No data yet" in capsys.readouterr().out
    assert cli.main(["get", "models", "-o", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    out.pop("overhead")
    assert out.pop("damage") == {"tickets": [], "models": {}}
    assert out.pop("quality_bias") == {"bias": "balanced", "days": 30, "rows": [], "total_week_delta": 0}
    assert out == {"rows": [], "picks": [], "builds": [], "escalated": [], "learning": True, "min_samples": 5,
                   "effort": {"rows": [], "suggestions": []}}


def test_models_populated_text_and_json(proj, capsys):
    store = Store(proj.db_path)
    seed(store, model="haiku", good=6)
    seed(store, model="sonnet", good=6)
    seed(store, role="tester", model="haiku", good=1, complexity="medium")
    assert cli.main(["get", "models", "-a", "reviewer"]) == 0
    out = capsys.readouterr().out
    row = next(ln.split() for ln in out.splitlines() if ln.startswith("reviewer  claude  haiku"))
    assert row[5:8] == ["6", "6", "100%"] and "PICKS NOW" in out
    assert "tester" not in out
    cli.main(["get", "models", "-o", "json"])
    d = json.loads(capsys.readouterr().out)
    pick = next(p for p in d["picks"] if p["role"] == "reviewer")
    assert pick["model"] == "haiku" and pick["reason"].startswith("learned:")
    assert "tester" not in {p["role"] for p in d["picks"]}  # koi has no such role any more; its runs still count
    row = next(r for r in d["rows"] if r["role"] == "tester")
    assert row["judged"] == 1 and row["total"] == 1


def seed_builds(cfg, low=6, top=6, low_cost=1.0, top_cost=3.0):
    """Merged medium tickets: `low` started on sonnet to try it, `top` on opus."""
    from test_build_compare import build
    board, store = Board.for_config(cfg), Store(cfg.db_path)
    for n, model, cost in ((low, "sonnet", low_cost), (top, "opus", top_cost)):
        for _ in range(n):
            build(board, store, model, cost, reason="explore: sonnet instead of opus" if model == "sonnet" else "")


def test_build_comparison_in_both_views(proj, capsys, monkeypatch):
    settings.set_value("project", "demo", "models.quality_bias", "quality")
    seed_builds(proj)
    command = "koi set config models.routing.builder.medium medium"
    for width in (80, 120):
        monkeypatch.setattr(textfmt, "width", lambda: width)
        for args in (["get", "models"], ["get", "models", "-a"]):
            assert cli.main(args) == 0
            out = capsys.readouterr().out
            assert " ".join(out.split()).count("costs $2.00 less than one started on opus") == 1
            assert f"\n  {command}\n" in out and max(map(len, out.splitlines())) <= width
            assert ("MEDIUM BUILDS WITH CLAUDE (first built since" in out) == ("-a" in args)
    cli.main(["get", "models", "-o", "json"])
    (b,) = json.loads(capsys.readouterr().out)["builds"]
    assert b["enough"] and b["command"] == command and [g["merged"] for g in b["groups"]] == [6, 6]
    cli.main(["get", "models", "reviewer", "-o", "json"])
    assert "builds" not in json.loads(capsys.readouterr().out)
    cli.main(["get", "models", "builder", "-o", "json"])
    assert json.loads(capsys.readouterr().out)["builds"]


def test_too_few_builds_show_only_with_all(proj, capsys):
    seed_builds(proj, low=1)
    cli.main(["get", "models"])
    assert "Medium builds" not in capsys.readouterr().out
    cli.main(["get", "models", "-a"])
    out = capsys.readouterr().out
    assert "still needed: sonnet 4 more." in out and "models.routing.builder" not in out


def test_unjudged_runs_listed_without_scores(proj):
    store = Store(proj.db_path)
    store.add_run("T-1", "reviewer", "haiku")
    rep = modelstats.report(store, proj)
    assert rep["rows"][0]["judged"] == 0 and rep["rows"][0]["total"] == 1 and rep["rows"][0]["success_rate"] is None
    assert rep["picks"] == []


def test_show_prints_model_reason(proj, capsys):
    t = Board(proj.board_dir).create("Thing")
    Store(proj.db_path).add_run(t.id, "reviewer", "haiku", model_reason="default routing: x")
    assert cli.main(["describe", t.id]) == 0
    assert "(last run haiku: default routing: x)" in capsys.readouterr().out


def test_quality_bias_section(proj, capsys):
    settings.set_value("project", "demo", "models.quality_bias", "quality")
    store = Store(proj.db_path)
    seed(store, model="haiku", good=6, complexity="medium")
    seed(store, role="reviewer", model="opus", good=3, complexity="medium")
    store.db.execute("UPDATE runs SET status='finished'")  # running ones have no cost yet
    store.db.commit()
    assert cli.main(["get", "models", "-a"]) == 0
    out = capsys.readouterr().out
    assert "QUALITY BIAS: QUALITY (MODELS.QUALITY_BIAS)" in out.upper() and "EST. $/WEEK" in out
    assert "Expected change: unknown per week" in out and "unknown: a model has no run" in out
    assert cli.main(["get", "models", "reviewer", "-o", "json"]) == 0
    rows = json.loads(capsys.readouterr().out)["quality_bias"]["rows"]
    assert [(r["role"], r["before"], r["after"]) for r in rows] == [("reviewer", "sonnet", "opus")]
    settings.set_value("project", "demo", "models.quality_bias", "cost")
    cli.main(["get", "models", "-a"])
    assert "cheapest good-enough models (no change)" in capsys.readouterr().out


def test_short_view_has_picks_only(proj, capsys):
    store = Store(proj.db_path)
    seed(store, model="haiku", good=6)
    seed(store, model="sonnet", good=1, bad=5)
    assert cli.main(["-p", "demo", "get", "models"]) == 0
    out = capsys.readouterr().out
    row = next(ln for ln in out.splitlines() if ln.startswith("reviewer "))
    assert "haiku" in row and "learned" in row and "100%" in row and "$0.50" in row
    assert "SCORES" not in out and "QUALITY BIAS" not in out
    assert out.rstrip().endswith("koi -p demo get models -a")


def test_short_view_marks_a_pick_that_differs_from_the_default(proj, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    store = Store(proj.db_path)
    seed(store, model="haiku", good=6, complexity="medium")
    seed(store, model="sonnet", good=6, complexity="medium")
    store.db.execute("UPDATE runs SET cost_usd = 2 WHERE model = 'sonnet'")
    store.db.commit()
    settings.set_value("project", "demo", "models.quality_bias", "cost")
    cli.main(["get", "models"])
    assert "haiku, not sonnet" in capsys.readouterr().out


@pytest.mark.parametrize("columns", [80, 120])
def test_no_line_is_too_wide(proj, capsys, monkeypatch, columns):
    monkeypatch.setattr(textfmt, "width", lambda: columns)
    monkeypatch.setattr("koi.views.damage.width", lambda: columns)
    store = Store(proj.db_path)
    for model in ("haiku", "sonnet", "opus"):
        for risk in ("normal", "sensitive"):
            seed(store, model=model, good=6, complexity="medium", risk=risk)
            seed(store, role="reviewer", model=model, good=1, complexity="large", risk=risk)
    store.db.execute("UPDATE runs SET status='finished'")
    store.db.commit()
    for args in (["get", "models"], ["get", "models", "-a"]):
        assert cli.main(args) == 0
        out = capsys.readouterr().out
        wide = [ln for ln in out.splitlines() if len(ln) > columns]
        assert not wide, wide
    assert "reviewer" in out
