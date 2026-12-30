"""Data for agents in the dashboard (T-422): DATA rows of Needs you and Allow/Skip."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from koi import config as config_mod
from koi import dashboard, data_requests, settings
from koi.board import Board
from koi.datadetect import Candidate
from koi.store import Store
from koi.web import assets
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

EVIL = '<img src=x onerror="alert(1)">'


@pytest.fixture
def seeded(web, tmp_path):  # noqa: F811
    """Project webby with koi's proposal (a db, a folder) and two requests by agents."""
    cfg = config_mod.load("webby")
    store = Store(cfg.db_path)
    for n in ("photos", "extra", "more"):
        (tmp_path / n).mkdir()
    data_requests.save_proposal(cfg, store, [Candidate("shop.db", "sqlite", 2048, "app.py:3"),
                                             Candidate(str(tmp_path / "photos"), "folder", 5, "untracked folder")])
    data_requests.add_requests(cfg, store, "T-7", "programmer", [
        {"path": str(tmp_path / "extra"), "size": 3 * 1024 * 1024, "why": EVIL},
        {"path": str(tmp_path / "more"), "size": 1, "why": ""}], "2026-12-23")
    return SimpleNamespace(url=web, tmp=tmp_path, cfg=cfg, store=store)


def get(s, path):
    status, text = call(s.url + path)
    assert status == 200, text
    return json.loads(text)


def post(s, verb, body, token="tok", project="webby"):
    status, text = call(f"{s.url}/api/data/{project}/{verb}", body, token=token)
    return status, json.loads(text)


def needs(s):
    return get(s, "/api/actions")["actions"]


def saved():
    return settings.get("project", "webby", "runner.mounts")["value"]


def test_needs_you_lists_data_rows_after_ticket_rows(seeded):
    board = Board.for_config(seeded.cfg)
    t = board.create("Feature", "## Goal\nx\n")
    board.update(t.id, log="x", human_actions=[{"id": "A1", "what": "Look", "blocking": False, "status": "open"}])
    rows = needs(seeded)
    assert [(r["ticket"], r["id"]) for r in rows] == [(t.id, "A1"), ("DATA", "A1"), ("DATA", "R1"), ("DATA", "R2")]
    a1, r1 = rows[1], rows[2]
    assert all(r["kind"] == "data" and r["project"] == "webby" and not r["blocking"] for r in rows[1:])
    assert a1["item"] == "proposal" and [p["size_text"] for p in a1["paths"]] == ["2 KB", "5 B"]
    assert r1["item"] == "request" and (r1["asked_by"], r1["role"], r1["reason"]) == ("T-7", "programmer", EVIL)
    assert r1["paths"][0]["path"] == str(seeded.tmp / "extra") and r1["paths"][0]["size_text"] == "3 MB"


def test_an_unreadable_board_does_not_hide_data_rows(seeded, monkeypatch):
    from koi.web import api_activity
    monkeypatch.setattr(api_activity.Board, "for_config", lambda cfg: 1 / 0)
    assert [r["id"] for r in needs(seeded)] == ["A1", "R1", "R2"]


def test_allow_request_adds_the_path_and_skip_hides_for_good(seeded):
    extra, more = str(seeded.tmp / "extra"), str(seeded.tmp / "more")
    assert post(seeded, "allow", {"id": "R1"})[0] == 200
    assert saved() == [extra]
    assert post(seeded, "skip", {"id": "R2"})[0] == 200
    assert saved() == [extra] and [r["id"] for r in needs(seeded)] == ["A1"]
    cfg = config_mod.load("webby")
    assert data_requests.wanted(cfg, data_requests.load(seeded.store), [more, extra]) == []  # never asked again


def test_allow_part_of_the_proposal(seeded):
    status, d = post(seeded, "allow", {"id": "A1", "paths": ["shop.db"]})
    assert status == 200 and "1 path" in d["message"]
    assert saved() == ["shop.db"] and [r["id"] for r in needs(seeded)] == ["R1", "R2"]


def test_bad_posts_change_nothing(seeded):
    assert post(seeded, "allow", {"id": "R1"}, token="wrong")[0] == 403
    assert post(seeded, "allow", {})[0] == 400
    assert post(seeded, "allow", {"id": "A1", "paths": "shop.db"})[0] == 400
    assert post(seeded, "allow", {"id": "A1", "paths": ["/etc/other"]})[0] == 400
    assert post(seeded, "skip", {"id": "R9"})[0] == 404
    assert post(seeded, "allow", {"id": "R1"}, project="nope")[0] == 404
    assert post(seeded, "mounts", {"mounts": ["shop.db"]})[0] == 404  # the list is changed with koi set config
    assert saved() is None and len(needs(seeded)) == 3


def test_container_gets_the_host_home_so_secret_folders_are_recognised():
    a = dashboard.run_args(config_mod.GlobalConfig(), "c", "/home/me/.koi", None, 1000, 1000, host_home="/home/me")
    assert "HOME=/home/me" in a and a[a.index("HOME=/home/me") - 1] == "-e"


def test_agent_text_only_as_text_nodes_and_module_is_small():
    from koi.web import api_data
    js = (assets.JS_DIR / "data.js").read_text()
    assert ".innerHTML" not in js and "insertAdjacentHTML" not in js
    assert assets.JS_PARTS.index("data.js") < assets.JS_PARTS.index("main.js")
    src = Path(api_data.__file__).read_text()
    assert len(src.splitlines()) <= 400 and "web.server" not in src


def test_failed_fetch_row_fetch_again_and_dismiss(seeded, monkeypatch):
    import subprocess

    from koi import remote_data, remote_data_config
    from koi.web import common

    sources = remote_data_config.parse({"stats": {"run": "exit 3"}, "db": {"run": "true"}})
    load = common.load_project
    monkeypatch.setattr(common, "load_project", lambda name: (cfg := load(name), setattr(cfg, "remote_data", sources))[0])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("a process was started"))
    failure = {"result": "exit code 3", "output": EVIL, "finished": "2026-12-23T10:00:00+00:00"}
    remote_data.save(seeded.store, "stats", {"state": "failed", "open": True, "started": "2026-12-23T09:59:00+00:00",
                                             "fetched": "2026-12-20T09:00:00+00:00", "failure": failure, **failure})
    rows = needs(seeded)
    assert [r["id"] for r in rows] == ["F-stats", "A1", "R1", "R2"]
    row = rows[0]
    assert (row["kind"], row["item"], row["ticket"], row["queued"]) == ("data", "fetch", "DATA", False)
    assert row["why"] == "agents keep using the copy from 2026-12-20T09:00+00:00" and row["output"] == EVIL
    assert post(seeded, "fetch", {"id": "F-stats"}, token="bad")[0] == 403
    status, body = post(seeded, "fetch", {"id": "F-stats"})
    assert status == 200 and "queued" in body["message"] and needs(seeded)[0]["queued"]
    assert remote_data.pending_request(seeded.store, "stats", {})["by"] == "you (dashboard)"
    assert post(seeded, "fetch", {"id": "F-stats"})[0] == 400  # already queued
    assert post(seeded, "dismiss", {"id": "F-stats"})[0] == 200
    assert [r["id"] for r in needs(seeded)] == ["A1", "R1", "R2"]
    assert post(seeded, "dismiss", {"id": "F-stats"})[0] == 404
