"""Decisions visible in koi describe/why/status, the dashboard API (T-235)."""

import json

import pytest
from koi import ops_status
from koi.store import Store
from koi.web.server import load_project

from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)


def test_decision_text_is_one_plain_line(tmp_path):
    st = Store(tmp_path / "k.db")
    st.decision("model", "sonnet", "small change", "T-3")
    d = st.decisions("T-3")[0]
    assert ops_status.decision_text(d, ticket=False).endswith("model: sonnet - small change")
    assert "T-3 model: sonnet" in ops_status.decision_text(d)


def test_decisions_text_empty_and_filled(tmp_path):
    st = Store(tmp_path / "k.db")
    assert ops_status.decisions_text(st, "T-1") == "no decisions recorded for T-1 yet"
    assert ops_status.decisions_text(st) == "no decisions recorded yet"
    st.decision("start", "programmer", "ready", "T-1")
    st.decision("pacing", "pause", "limit")
    assert "start: programmer - ready" in ops_status.decisions_text(st, "T-1")
    assert "pacing" not in ops_status.decisions_text(st, "T-1")
    assert "pacing: pause" in ops_status.decisions_text(st)


def test_ticket_detail_lists_its_decisions(web, home):
    cfg = load_project("webby")
    st = Store(cfg.db_path)
    from koi.board import Board
    t = Board.for_config(cfg).create("x", "## Goal\nx\n", status="planned")
    st.decision("split", "single", "small", t.id)
    st.decision("pacing", "pause", "limit")
    detail = json.loads(call(f"{web}/api/projects/webby/tickets/{t.id}")[1])
    assert [(d["kind"], d["choice"]) for d in detail["decisions"]] == [("split", "single")]


def test_cli_describe_shows_decisions(home, tmp_path, capsys):
    from koi import cli
    from test_supervisor_web import make_repo
    from koi import projects
    projects.init_project(make_repo(tmp_path, "webby"), "webby")
    cfg = load_project("webby")
    from koi.board import Board
    t = Board.for_config(cfg).create("x", "## Goal\nx\n", status="planned")
    assert cli.main(["-p", "webby", "describe", t.id]) == 0
    assert "No decisions recorded" in capsys.readouterr().out
    Store(cfg.db_path).decision("merge", "merged", "checks passed", t.id)
    assert cli.main(["-p", "webby", "describe", t.id]) == 0
    assert ["merge", "merged", "checks", "passed"] in [ln.split()[2:] for ln in capsys.readouterr().out.splitlines()]
    assert cli.main(["-p", "webby", "describe", t.id.lower()]) == 0
    assert ["merge", "merged", "checks", "passed"] in [ln.split()[2:] for ln in capsys.readouterr().out.splitlines()]


def test_cli_release_decisions_show_the_input(home, tmp_path, capsys):
    from koi import cli
    from test_supervisor_web import make_repo
    from koi import projects
    projects.init_project(make_repo(tmp_path, "webby2"), "webby2")
    cfg = load_project("webby2")
    st = Store(cfg.db_path)
    st.decision("release", "wait", "T-1 belongs to T-0", None, {"tickets": ["T-1 x"], "lines": ["- a"], "open_children": {"T-0": ["T-2"]}})
    st.decision("release", "release", "small model: yes, ok", None, {"prompt": "PROMPT line1\nline2"})
    assert cli.main(["-p", "webby2", "get", "release", "--decisions"]) == 0
    out = capsys.readouterr().out
    assert "PROMPT line1" in out and "the model was not asked" in out and "T-0" in out
    assert cli.main(["-p", "webby2", "get", "release"]) == 0
    out = capsys.readouterr().out
    assert "T-1 belongs to T-0" in out and "PROMPT line1" not in out
    assert cli.main(["-p", "webby2", "get", "release", "--decisions", "-n", "1", "-o", "json"]) == 0
    assert [d["choice"] for d in json.loads(capsys.readouterr().out)] == ["release"]
    with pytest.raises(SystemExit) as e:
        cli.main(["-p", "webby2", "describe", "release"])
    assert e.value.code == 2
