"""Web layout guard (T-349): koi.css and the page script are split into small parts served as bundles (/koi.css, /app.js)."""
from pathlib import Path

from webpage import page_source
from koi.web import assets

LINE_GUIDE = 400


def test_css_parts_exist_and_are_small():
    for part in assets.CSS_PARTS:
        f = assets.CSS_DIR / part
        assert f.is_file(), part
        assert len(f.read_text().splitlines()) <= LINE_GUIDE, part
    assert not (assets.STATIC / "koi.css").exists()


def test_bundle_is_the_parts_in_order():
    want = b"".join(f"/* --- {p} --- */\n".encode() + (assets.CSS_DIR / p).read_bytes() for p in assets.CSS_PARTS)
    assert assets.css_bundle() == want


def test_get_koi_css_returns_the_bundle(tmp_path, monkeypatch):
    import threading
    import urllib.request
    from koi.web import server
    monkeypatch.setenv("KOI_HOME", str(tmp_path))
    srv = server.make_server("127.0.0.1", 0) if hasattr(server, "make_server") else None
    assert srv is not None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        body = urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/koi.css").read()
    finally:
        srv.shutdown()
    assert body == assets.css_bundle()


def test_js_parts_exist_and_are_small():
    for part in assets.JS_PARTS:
        f = assets.JS_DIR / part
        assert f.is_file(), part
        assert len(f.read_text().splitlines()) <= LINE_GUIDE, part
    assert sorted(p.name for p in assets.JS_DIR.glob("*.js")) == sorted(assets.JS_PARTS)  # no orphan part


def test_index_html_is_small_and_has_one_external_script():
    text = (assets.STATIC / "index.html").read_text()
    assert len(text.splitlines()) <= LINE_GUIDE
    assert '<script src="/app.js"></script>' in text
    assert text.count("<script>") == 2  # the theme script and the token line


def test_js_bundle_is_the_parts_in_order():
    want = b"".join(f"// --- {p} ---\n".encode() + (assets.JS_DIR / p).read_bytes() for p in assets.JS_PARTS)
    assert assets.js_bundle() == want
    assert page_source().endswith(want.decode())


def test_js_bundle_passes_node_check(tmp_path):
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    f = tmp_path / "app.js"
    f.write_bytes(assets.js_bundle())
    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_server_modules_are_small_and_never_import_server():
    """server.py keeps routing only; each area has its own api_* module (T-351, T-352)."""
    from koi import web
    for f in Path(web.__path__[0]).glob("*.py"):
        text = f.read_text()
        assert len(text.splitlines()) <= LINE_GUIDE, f.name
        assert f.name == "server.py" or ("web.server" not in text and "import server" not in text), f.name
