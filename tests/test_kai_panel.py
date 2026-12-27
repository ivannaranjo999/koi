"""The kAI panel: the vendored files it loads, how the dashboard serves them and what ships."""
import hashlib
import http.client
import re
import threading
import tomllib
from pathlib import Path

import pytest

from koi import __version__, dashboard
from koi.web import assets, server

ROOT = Path(__file__).resolve().parent.parent
KAI_JS = (assets.JS_DIR / "kai.js").read_text()


def serve(lan=None):
    srv = server.make_server("127.0.0.1", 0, token="t", lan=lan)
    target = srv.lan_server if lan else srv
    threading.Thread(target=target.serve_forever, daemon=True).start()
    return srv, target


def get(target, path, host="localhost"):
    c = http.client.HTTPConnection("127.0.0.1", target.server_address[1], timeout=5)
    c.request("GET", path, headers={"Host": host})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


@pytest.fixture
def local():
    srv, target = serve()
    yield target
    target.shutdown()
    srv.server_close()


@pytest.mark.parametrize("name,ctype", sorted(assets.VENDOR.items()))
def test_vendor_file_type_and_cache(local, name, ctype):
    r, body = get(local, f"/vendor/{name}?v={__version__}")
    assert r.status == 200 and r.headers["Content-Type"] == ctype
    assert "immutable" in r.headers["Cache-Control"]
    assert body == (assets.VENDOR_DIR / name).read_bytes()


@pytest.mark.parametrize("name", ["README.md", "nope.js", "../index.html", "%2e%2e/index.html", ""])
def test_vendor_unknown_name_is_404(local, name):
    assert get(local, "/vendor/" + name)[0].status == 404


def test_other_answers_are_not_cached(local):
    assert get(local, "/app.js")[0].headers["Cache-Control"] == "no-store"


def test_page_carries_the_version_and_loads_nothing_from_vendor(local):
    html = get(local, "/")[1].decode()
    assert f'data-v="{__version__}"' in html
    assert "/vendor/" not in html and 'aria-expanded="false" aria-controls="kaiPanel"' in html


def test_lan_without_a_device_is_refused():
    lan = server.LanConfig(0, {"koi.lan:7778"}, host="127.0.0.1")
    srv, target = serve(lan)
    try:
        assert get(target, "/vendor/xterm.js", host="koi.lan:7778")[0].status == 401
        for name in assets.PAGE_FONTS:  # the pairing page needs its fonts before the device is paired
            assert get(target, "/vendor/" + name, host="koi.lan:7778")[0].status == 200
        assert get(target, "/vendor/NerdSymbols.woff2", host="koi.lan:7778")[0].status == 401
    finally:
        target.shutdown()
        target.server_close()
        srv.server_close()


@pytest.mark.parametrize("name", ["a.js", "b.css", "c.woff2", "d.sh"])
def test_code_hash_covers_the_new_types(tmp_path, monkeypatch, name):
    monkeypatch.setattr(dashboard, "PACKAGE", tmp_path)
    before = dashboard.code_hash()
    (tmp_path / name).write_text("x")
    assert dashboard.code_hash() != before


def test_package_data_has_the_vendor_files():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["koi"]
    assert "web/static/vendor/*" in data
    assert all((assets.VENDOR_DIR / name).is_file() for name in assets.VENDOR)


def test_vendor_readme_sums_match():
    readme = (assets.VENDOR_DIR / "README.md").read_text()
    sums = {n: h for h, n in re.findall(r"^([0-9a-f]{64})  (\S+)$", readme, re.M)}
    assert set(sums) == {p.name for p in assets.VENDOR_DIR.iterdir() if p.name != "README.md"}
    for name, digest in sums.items():
        assert hashlib.sha256((assets.VENDOR_DIR / name).read_bytes()).hexdigest() == digest, name


def test_exit_closes_the_panel_instead_of_reconnecting():
    assert "if (e.code === 1000) return kaiShow(false" in KAI_JS


def test_terminal_box_has_nothing_the_fit_does_not_subtract():
    css = (assets.STATIC / "css" / "kai.css").read_text()
    rule = re.search(r"^\.kaiterm\{([^}]*)\}", css, re.M)[1]
    assert "padding" not in rule and "border" not in rule
    assert re.search(r"^\.kaigrip\{[^}]*z-index:21", css, re.M)  # above the terminal, or the edge cannot be dragged


def test_panel_script():
    assert assets.JS_PARTS.index("kai.js") < assets.JS_PARTS.index("main.js")
    assert "kai.css" in assets.CSS_PARTS
    assert '["koi-kai", TOKEN]' in KAI_JS and "innerHTML" not in KAI_JS
    assert not re.search(r"https?://", KAI_JS)


def test_the_terminal_can_write_the_clipboard_but_not_read_it():
    js = (assets.STATIC / "js" / "kai.js").read_text()
    assert "registerOscHandler(52, kaiCopy)" in js and "clipboard.read" not in js


def test_links_open_only_with_a_modifier_key():
    js = (assets.STATIC / "js" / "kai.js").read_text()
    assert "registerLinkProvider" in js and "if (e.ctrlKey || e.metaKey) window.open(" in js and "noopener" in js


def test_screenshot_paths_open_in_the_picture_viewer():
    js = (assets.STATIC / "js" / "pictures.js").read_text()
    assert assets.JS_PARTS.index("pictures.js") < assets.JS_PARTS.index("kai.js")
    assert "kaiPictures(term, y)" in KAI_JS and "innerHTML" not in js
    page = (assets.STATIC / "index.html").read_text()
    for name in set(re.findall(r'\$\("#(pic\w+)"\)', js)):
        assert f'id="{name}"' in page
    path = re.search(r"const PIC_PATH = /(.*)/gi;", js)[1].replace(r"\/", "/")
    found = re.search(path, "~/.koi/state/projects/shop/runs/01996-T-475-uiux/out/shots/home-1280.png (53KB)")
    assert found.groups() == ("shop", "1996", "home-1280.png")
