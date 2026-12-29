"""Gates and failed deploys in the dashboard (T-466): GET /api/gates, its four actions, the ticket view and the card."""
import json
import urllib.request
from types import SimpleNamespace

import pytest
import yaml

from webpage import page_source
from koi import config as config_mod, deploys, gates, paths, proof
from koi.board import Board
from koi.store import Store
from koi.web import api_gates, assets
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

EVIL = '<img src=x onerror="alert(1)">'
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def waits(board, title, checklist, run=1):
    t = board.create(title, "## Goal\nx\n")
    gate = gates.new_gate(None, "approve", checklist, run, "2026-12-22T10:00:00+00:00")
    board.update(t.id, log="x", status="approve", gate=gate)
    return t.id


@pytest.fixture
def seeded(web, tmp_path):  # noqa: F811
    """One gate with a screenshot, one without, and a failed deploy of `dev`."""
    file = paths.project_config("webby")
    raw = yaml.safe_load(file.read_text()) or {}
    raw.setdefault("commands", {})["deploy"] = {"dev": {"run": "true"}}
    raw["workflow"] = "design"
    file.write_text(yaml.safe_dump(raw))
    cfg = config_mod.load("webby")
    board = Board.for_config(cfg)
    shots = waits(board, "New home page", [EVIL])
    out = tmp_path / "out" / "shots"
    out.mkdir(parents=True)
    (out / "desktop.png").write_bytes(PNG)
    proof.collect(tmp_path / "out", paths.proofs_dir("webby") / shots, 1, "uiux")
    bare = waits(board, "Settings page", [])
    store = Store(cfg.db_path)
    deploys.save(store, "dev", {"state": "failed", "open": True, "sha": "abcdef012345", "result": "exit code 1",
                                "finished": "2026-12-22T11:00:00+00:00", "output": EVIL})
    return SimpleNamespace(url=web, board=board, store=store, shots=shots, bare=bare)


def view(s):
    status, text = call(s.url + "/api/gates")
    assert status == 200, text
    return json.loads(text)


def post(s, path, body=None, token="tok"):
    status, text = call(s.url + path, {"project": "webby", **(body or {})}, token=token)
    return status, json.loads(text)


def test_lists_gates_with_screenshots_and_failed_deploys(seeded):
    d = view(seeded)
    first, second = d["gates"]
    assert (first["ticket"], first["id"], first["checklist"]) == (seeded.shots, "G1", [EVIL])
    assert first["since"] == "2026-12-22T10:00:00+00:00"
    assert [x["name"] for x in first["shots"]] == ["desktop.png"] and first["shots_left_out"] == ""
    with urllib.request.urlopen(seeded.url + first["shots"][0]["url"]) as r:  # no repository is needed for this
        assert r.read() == PNG
    assert second["ticket"] == seeded.bare and second["shots"] == []
    assert first["changed"] == ""
    seeded.board.update(seeded.bare, gate={**seeded.board.get(seeded.bare).meta["gate"], "changed": f"Changed: {EVIL}"})
    assert view(seeded)["gates"][1]["changed"] == f"Changed: {EVIL}"
    assert 'g.changed ? el("p",{class:"why"}, g.changed)' in page_source()
    (deploy,) = d["deploys"]
    assert (deploy["env"], deploy["what"], deploy["result"], deploy["queued"]) == ("dev", "abcdef0", "exit code 1", False)
    assert deploy["output"] == EVIL


def test_approve_and_answer_write_the_gate_only(seeded):
    status, d = post(seeded, f"/api/gates/{seeded.shots}/G1/approve")
    assert status == 200 and "G1 approved" in d["message"]
    status, d = post(seeded, f"/api/gates/{seeded.bare}/G1/answer", {"text": " bigger title "})
    assert status == 200, d
    a, b = seeded.board.get(seeded.shots), seeded.board.get(seeded.bare)
    assert (a.meta["gate"]["state"], a.status) == ("approved", "approve")
    assert (b.meta["gate"]["state"], b.meta["gate"]["text"]) == ("answered", "bigger title")
    assert view(seeded)["gates"] == []


def test_errors_change_nothing(seeded):
    before = seeded.board.get(seeded.bare).text()
    base = f"/api/gates/{seeded.bare}"
    for text in ("", "   "):
        assert post(seeded, base + "/G1/answer", {"text": text})[0] == 400
    status, d = post(seeded, base + "/G7/approve")
    assert status == 400 and "no open gate G7" in d["error"]
    assert post(seeded, "/api/gates/T-999/G1/approve")[0] == 404
    assert post(seeded, "/api/gates/*/G1/approve")[0] == 404
    assert post(seeded, "/api/deploys/prod/retry")[0] == 404
    for path in (base + "/G1/approve", "/api/deploys/dev/retry", "/api/deploys/dev/dismiss"):
        assert post(seeded, path, token="wrong")[0] == 403
        assert call(seeded.url + path, {"project": "webby"}, token=None)[0] == 403
    assert seeded.board.get(seeded.bare).text() == before
    assert deploys.pending_request(seeded.store, "dev", {}) is None


def test_try_again_queues_exactly_one_deploy(seeded):
    assert post(seeded, "/api/deploys/dev/retry")[0] == 200
    first = deploys.pending_request(seeded.store, "dev", {})
    status, d = post(seeded, "/api/deploys/dev/retry")
    assert status == 400 and "already queued" in d["error"]
    assert deploys.pending_request(seeded.store, "dev", {}) == first
    assert view(seeded)["deploys"][0]["queued"]


def test_dismiss_removes_the_row(seeded):
    assert post(seeded, "/api/deploys/dev/dismiss")[0] == 200
    assert view(seeded)["deploys"] == []
    assert post(seeded, "/api/deploys/dev/dismiss")[0] == 404
    assert deploys.pending_request(seeded.store, "dev", {}) is None


def test_ticket_view_shows_its_gate(seeded):
    detail = json.loads(call(f"{seeded.url}/api/projects/webby/tickets/{seeded.shots}")[1])
    assert detail["waits_ok"] and detail["gate"]["id"] == "G1" and detail["gate"]["shots"]


def test_an_unreadable_project_does_not_hide_the_others(seeded, monkeypatch):
    monkeypatch.setattr(config_mod, "projects", lambda: ["gone", "webby"])
    assert len(api_gates.gates_view()["gates"]) == 2


def test_script_is_bundled_and_never_uses_inner_html():
    assert "gates.js" in assets.JS_PARTS
    assert "innerHTML" not in (assets.JS_DIR / "gates.js").read_text().replace("never innerHTML", "")


def test_a_gate_says_when_pictures_are_left_out(seeded, tmp_path):
    out = tmp_path / "many" / "shots"
    out.mkdir(parents=True)
    for i in range(14):
        (out / f"phone-{i}.png").write_bytes(PNG + bytes([i]))
    proof.collect(tmp_path / "many", paths.proofs_dir("webby") / seeded.shots, 2, "uiux")
    row = next(g for g in view(seeded)["gates"] if g["ticket"] == seeded.shots)
    assert len(row["shots"]) == 12 and row["shots_left_out"] == "12 of 14 pictures"
    assert b"g.shots_left_out" in assets.js_bundle()
