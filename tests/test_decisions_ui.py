"""Decisions visible in koi why/show/status, the dashboard API and Telegram (T-235)."""

import json

import pytest

from koi import ops
from koi.store import Store
from koi.web.server import load_project

from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)
from test_telegram import env, say  # noqa: F401  (fixtures)


def test_decision_text_is_one_plain_line(tmp_path):
    st = Store(tmp_path / "k.db")
    st.decision("model", "sonnet", "small change", "T-3")
    d = st.decisions("T-3")[0]
    assert ops.decision_text(d, ticket=False).endswith("model: sonnet - small change")
    assert "T-3 model: sonnet" in ops.decision_text(d)


def test_decisions_text_empty_and_filled(tmp_path):
    st = Store(tmp_path / "k.db")
    assert ops.decisions_text(st, "T-1") == "no decisions recorded for T-1 yet"
    assert ops.decisions_text(st) == "no decisions recorded yet"
    st.decision("start", "programmer", "ready", "T-1")
    st.decision("pacing", "pause", "limit")
    assert "start: programmer - ready" in ops.decisions_text(st, "T-1")
    assert "pacing" not in ops.decisions_text(st, "T-1")
    assert "pacing: pause" in ops.decisions_text(st)


def test_telegram_why(env):
    e, _, _ = env
    t = e.board.create("x", "## Goal\nx\n", status="planned")
    assert say(env, "/why") == "usage: /why T-3"
    assert "no decisions" in say(env, f"/why {t.id}")
    e.store.decision("retry", "attempt 2", "programmer failed: boom", t.id)
    assert "retry: attempt 2 - programmer failed: boom" in say(env, f"/why {t.id.lower()}")
    num = t.id.split("-", 1)[1].lstrip("0") or "0"
    assert "retry: attempt 2" in say(env, f"/why {num}")
    assert "/why" in say(env, "/help")


def test_show_and_status_list_decisions(env):
    e, _, _ = env
    t = e.board.create("x", "## Goal\nx\n", status="planned")
    e.store.decision("model", "opus", "hard ticket", t.id)
    assert "decisions" in ops.show_text(e.cfg, e.board, e.store, t.id)
    assert "model: opus - hard ticket" in ops.show_text(e.cfg, e.board, e.store, t.id)
    assert "model: opus - hard ticket" in ops.status_text(e.cfg, e.store, e.board, True)


def test_api_decisions_and_ticket_detail(web, home):
    cfg = load_project("webby")
    code, body = call(f"{web}/api/decisions")
    assert code == 200 and json.loads(body) == {"decisions": []}
    st = Store(cfg.db_path)
    from koi.board import Board
    t = Board.for_config(cfg).create("x", "## Goal\nx\n", status="planned")
    st.decision("split", "single", "small", t.id)
    st.decision("pacing", "pause", "limit")
    d = json.loads(call(f"{web}/api/decisions?limit=5")[1])["decisions"]
    assert len(d) == 2 and d[0]["project"] == "webby" and d[0]["text"]
    d = json.loads(call(f"{web}/api/decisions?project=webby&ticket={t.id}")[1])["decisions"]
    assert [x["kind"] for x in d] == ["split"]
    d = json.loads(call(f"{web}/api/decisions?project=webby&ticket={t.id.lower()}")[1])["decisions"]
    assert [x["kind"] for x in d] == ["split"]
    detail = json.loads(call(f"{web}/api/projects/webby/tickets/{t.id}")[1])
    assert detail["decisions"][0]["choice"] == "single"
    assert json.loads(call(f"{web}/api/decisions?limit=abc")[1])["decisions"]


def test_cli_why(home, tmp_path, capsys):
    from koi import cli
    from test_supervisor_web import make_repo
    from koi import projects
    projects.init_project(make_repo(tmp_path, "webby"), "webby")
    cfg = load_project("webby")
    from koi.board import Board
    t = Board.for_config(cfg).create("x", "## Goal\nx\n", status="planned")
    assert cli.main(["-p", "webby", "why", t.id]) == 0
    assert "No decisions recorded" in capsys.readouterr().out
    Store(cfg.db_path).decision("merge", "merged", "checks passed", t.id)
    assert cli.main(["-p", "webby", "why", t.id]) == 0
    assert capsys.readouterr().out.splitlines()[-1].split()[2:] == ["merge", "merged", "checks", "passed"]
    assert cli.main(["-p", "webby", "why", t.id.lower()]) == 0
    assert capsys.readouterr().out.splitlines()[-1].split()[2:] == ["merge", "merged", "checks", "passed"]


def test_cli_why_release_shows_input(home, tmp_path, capsys):
    from koi import cli
    from test_supervisor_web import make_repo
    from koi import projects
    projects.init_project(make_repo(tmp_path, "webby2"), "webby2")
    cfg = load_project("webby2")
    st = Store(cfg.db_path)
    st.decision("release", "wait", "T-1 belongs to T-0", None, {"tickets": ["T-1 x"], "lines": ["- a"], "open_children": {"T-0": ["T-2"]}})
    st.decision("release", "release", "small model: yes, ok", None, {"prompt": "PROMPT line1\nline2"})
    assert cli.main(["-p", "webby2", "why", "release"]) == 0
    out = capsys.readouterr().out
    assert "PROMPT line1" in out and "the model was not asked" in out and "T-0" in out
