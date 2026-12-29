"""Ticket proof in the dashboard API and `koi describe` (T-417)."""

import json
import urllib.request

import pytest

from koi import paths, proof
from koi.board import Board
from koi.store import Store
from koi.views.ticket import render
from koi.web.server import load_project

from test_supervisor_web import call, home, web, make_repo  # noqa: F401  (fixtures)

BASE = "/api/projects/webby/tickets"


def _ticket(tmp_path=None, files=None, **meta):
    cfg = load_project("webby")
    board = Board.for_config(cfg)
    t = board.create("Proved", "body", status="planned", role="uiux")
    if meta:
        board.update(t.id, **meta)
    if files:
        out = tmp_path / "out"
        (out / "proof").mkdir(parents=True)
        for name, data in files.items():
            (out / "proof" / name).write_bytes(data)
        got = proof.collect(out, paths.proofs_dir(cfg.name) / t.id, 7, "uiux")
        board.update(t.id, proof=len(got.files))
    return cfg, board, t.id


def _show(cfg, board, tid):
    return render(cfg, board, Store(cfg.db_path), tid)


def test_view_and_files(web, home, tmp_path):
    _, _, tid = _ticket(tmp_path, {"cli.txt": b"$ koi status\nok\n", "page.png": b"\x89PNGdata"})
    code, body = call(f"{web}{BASE}/{tid}/proof")
    data = json.loads(body)
    assert code == 200 and data["no_proof"] == ""
    assert [f["stored"] for f in data["runs"][0]["files"]] == ["r7-cli.txt", "r7-page.png"]
    for name, ctype, want in (("r7-cli.txt", "text/plain; charset=utf-8", b"$ koi status\nok\n"),
                              ("r7-page.png", "image/png", b"\x89PNGdata")):
        with urllib.request.urlopen(f"{web}{BASE}/{tid}/proof/{name}") as r:
            assert r.headers["Content-Type"] == ctype and r.read() == want


@pytest.mark.parametrize("name", ["..%2Fsecret.txt", "%2E%2E%2Fsecret.txt", "..%5Csecret.txt", "..", ".hidden.txt",
                                  "proof.json", "page.html", "x.svg", "missing.txt", "%00.txt"])
def test_file_refuses_traversal_and_unknown_types(web, home, tmp_path, name):
    cfg, _, tid = _ticket(tmp_path, {"a.txt": b"a"})
    d = paths.proofs_dir(cfg.name)
    (d / "secret.txt").write_text("secret")
    for n in (".hidden.txt", "page.html", "x.svg"):
        (d / tid / n).write_text("x")
    assert call(f"{web}{BASE}/{tid}/proof/{name}")[0] == 404


def test_symlinks_are_not_served(web, home, tmp_path):
    cfg, board, tid = _ticket(tmp_path, {"a.txt": b"a"})
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    (paths.proofs_dir(cfg.name) / tid / "link.txt").symlink_to(secret)
    assert call(f"{web}{BASE}/{tid}/proof/link.txt")[0] == 404
    other = board.create("Linked dir", "b", status="planned", role="uiux").id
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "s.txt").write_text("secret")
    (paths.proofs_dir(cfg.name) / other).symlink_to(tmp_path / "elsewhere")
    assert call(f"{web}{BASE}/{other}/proof/s.txt")[0] == 404
    assert call(f"{web}{BASE}/{other}/proof")[0] == 404


@pytest.mark.parametrize("tid", ["T-999", "T-*", "..%2F.."])
def test_unknown_ticket(web, home, tid):
    assert call(f"{web}{BASE}/{tid}/proof")[0] == 404
    assert call(f"{web}{BASE}/{tid}/proof/a.txt")[0] == 404


def test_board_and_ticket_rows_carry_badge_fields(web, home, tmp_path):
    _, _, with_proof = _ticket(tmp_path, {"a.txt": b"a"})
    _, _, without = _ticket(no_proof_reason="docs only, nothing to run")
    rows = {t["id"]: t for t in json.loads(call(f"{web}/api/projects/webby")[1])["tickets"]}
    assert (rows[with_proof]["proof"], rows[with_proof]["no_proof"]) == (1, "")
    assert (rows[without]["proof"], rows[without]["no_proof"]) == (0, "docs only, nothing to run")


def test_reason_survives_the_gate_clearing_meta(web, home):
    cfg, _, tid = _ticket()
    st = Store(cfg.db_path)
    st.decision("proof", "none", "internal refactor only", tid)
    assert json.loads(call(f"{web}{BASE}/{tid}/proof")[1])["no_proof"] == "internal refactor only"
    st.decision("proof", "attached", "1 proof file(s)", tid)
    assert json.loads(call(f"{web}{BASE}/{tid}/proof")[1])["no_proof"] == ""


def test_show_prints_excerpt_and_image_path(web, home, tmp_path):
    text = "".join(f"line {i}\n" for i in range(30)).encode()
    cfg, board, tid = _ticket(tmp_path, {"cli.txt": b"\x1b[31m" + text, "page.png": b"\x89PNG"})
    out = _show(cfg, board, tid)
    assert "PROOF\nrun 7 uiux " in out and "    [31mline 0\n" in out and "\x1b" not in out
    assert "    line 19\n" in out and "line 20\n" not in out and "[... 10 more lines]" in out
    assert str(paths.proofs_dir(cfg.name) / tid / "r7-page.png") in out


def test_show_no_proof_and_none_yet(web, home):
    cfg, board, tid = _ticket(no_proof_reason="docs only, nothing to run")
    assert "No proof: docs only, nothing to run" in _show(cfg, board, tid)
    cfg, board, tid = _ticket()
    assert _show(cfg, board, tid).endswith("Proof: none yet")


def test_view_and_describe_say_what_was_left_out(web, home, tmp_path):
    cfg, board, tid = _ticket(tmp_path, {f"phone-{i:02}.png": bytes([i]) for i in range(14)})
    run = json.loads(call(f"{web}{BASE}/{tid}/proof")[1])["runs"][0]
    assert len(run["files"]) == 12 and run["left_out"] == "12 of 14 pictures"
    assert "(12 of 14 pictures)" in _show(cfg, board, tid)
