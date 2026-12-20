"""Run drawer screenshots (T-184): list and serve `out/shots/` images of a run."""

from koi.web.assets import page_source
import json
import urllib.request

from koi.store import Store
from koi.web.server import load_project, shot_file, ApiError

import pytest

from test_supervisor_web import call, home, web, make_repo  # noqa: F401  (fixtures)


def _run(shots_files=()):
    cfg = load_project("webby")
    st = Store(cfg.db_path)
    rid = st.add_run("T-1", "uiux", "sonnet")
    wd = cfg.runs_dir / f"{rid:05d}-T-1-uiux"
    (wd / "out" / "shots").mkdir(parents=True)
    for n in shots_files:
        (wd / "out" / "shots" / n).write_bytes(b"\x89PNGdata")
    st.db.execute("UPDATE runs SET workdir=? WHERE id=?", (str(wd), rid))
    st.db.commit()
    return rid, wd


def test_list_only_images_sorted(web, home):
    rid, wd = _run(["b.png", "a.PNG", "c.jpg", "d.webp", "e.txt", "f.gif"])
    code, body = call(f"{web}/api/projects/webby/runs/{rid}/shots")
    assert code == 200 and json.loads(body) == {"files": ["a.PNG", "b.png", "c.jpg", "d.webp"]}


def test_list_capped_at_20(web, home):
    rid, _ = _run([f"s{i:02}.png" for i in range(25)])
    assert len(json.loads(call(f"{web}/api/projects/webby/runs/{rid}/shots")[1])["files"]) == 20


def test_unknown_run_or_missing_dir_is_empty(web, home):
    assert json.loads(call(f"{web}/api/projects/webby/runs/99/shots")[1]) == {"files": []}
    rid, wd = _run()
    (wd / "out" / "shots").rmdir()
    assert json.loads(call(f"{web}/api/projects/webby/runs/{rid}/shots")[1]) == {"files": []}


def test_file_served_with_content_type(web, home):
    rid, _ = _run(["a.png"])
    with urllib.request.urlopen(f"{web}/api/projects/webby/runs/{rid}/shots/a.png") as r:
        assert r.status == 200 and r.headers["Content-Type"] == "image/png" and r.read() == b"\x89PNGdata"


@pytest.mark.parametrize("name", ["..%2F..%2Fstream.jsonl", "%2Fetc%2Fpasswd", "..", "a.txt", "..%5Ca.png", "missing.png", "%2e%2e%2fa.png"])
def test_file_rejects_traversal_and_non_images(web, home, name):
    rid, wd = _run(["a.png"])
    (wd / "out" / "stream.jsonl").write_text("x")
    code, _ = call(f"{web}/api/projects/webby/runs/{rid}/shots/{name}")
    assert code == 404


def test_symlink_is_not_served(web, home, tmp_path):
    rid, wd = _run()
    (tmp_path / "secret.png").write_bytes(b"s")
    (wd / "out" / "shots" / "l.png").symlink_to(tmp_path / "secret.png")
    assert call(f"{web}/api/projects/webby/runs/{rid}/shots/l.png")[0] == 404
    assert json.loads(call(f"{web}/api/projects/webby/runs/{rid}/shots")[1]) == {"files": []}


def test_page_has_screenshots_section():
    from koi.web import server
    html = page_source()
    assert "loadShots" in html and "Screenshots" in html
