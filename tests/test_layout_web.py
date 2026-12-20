"""Web layout guard (T-349): koi.css is split into small parts and served as one bundle."""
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
