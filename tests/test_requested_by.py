"""`requested_by` shown by `koi show` and in the dashboard ticket drawer (T-142)."""
from koi.web.assets import page_source
import json
import re
from pathlib import Path

import pytest

from koi import cli, config as config_mod, ops, projects
from koi.board import Board
from koi.store import Store

from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

INDEX = Path(__file__).resolve().parents[1] / "src/koi/web/static/index.html"


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def test_show_prints_requested_by_line_when_set(proj, capsys):
    t = Board(proj.board_dir).create("Thing", requested_by="Ada <ada@example.com>")
    assert cli.main(["show", t.id]) == 0
    out = capsys.readouterr().out
    assert "requested by: Ada <ada@example.com>" in out.splitlines()


def test_show_has_no_requested_by_line_when_absent(proj, capsys):
    t = Board(proj.board_dir).create("Old ticket")
    assert cli.main(["show", t.id]) == 0
    assert "requested by" not in capsys.readouterr().out


def test_show_text_is_the_one_shared_by_cli_and_telegram(proj):
    t = Board(proj.board_dir).create("Thing", requested_by="Ada <ada@example.com>")
    text = ops.show_text(proj, Board(proj.board_dir), Store(proj.db_path), t.id)
    assert text.startswith("requested by: Ada <ada@example.com>")


def test_detail_api_includes_requested_by_only_when_set(web):
    from koi.web.server import load_project

    board = Board(load_project("webby").board_dir)
    with_who = board.create("Asked", requested_by="Ada <ada@example.com>")
    without = board.create("Old")
    url = web + "/api/projects/webby/tickets/"
    got = json.loads(call(url + with_who.id)[1])
    assert got["requested_by"] == "Ada <ada@example.com>"
    assert "requested_by" not in json.loads(call(url + without.id)[1])


def test_names_with_markup_are_stored_and_returned_as_plain_strings(web):
    from koi.web.server import load_project

    evil = "<img src=x onerror=alert(1)> <x@example.com>"
    t = Board(load_project("webby").board_dir).create("Evil", requested_by=evil)
    got = json.loads(call(f"{web}/api/projects/webby/tickets/{t.id}")[1])
    assert got["requested_by"] == evil  # JSON string, escaped by the browser, not by the server


def test_drawer_renders_requested_by_with_text_nodes_and_email_tooltip():
    src = page_source()
    fn = re.search(r"function requestedBy\(v\)\{.*?\n\}", src, re.S)
    assert fn, "requestedBy helper missing"
    body = fn.group(0)
    assert "innerHTML" not in body and "insertAdjacentHTML" not in body
    assert "title:email" in body
    assert "requestedBy(t.requested_by)" in src
    # the drawer's requested-by line is built only with el(), so the name stays a text node
    assert re.search(r"el\(\"span\",\{id:\"reqBy\"", body)
