"""LAN listener: Host allow-list, device cookie, pairing, CSRF token (T-161)."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from koi import __version__, licence
from koi import devices
from koi.web import server

HOST = "192.168.1.5:7778"


def start(lan=True):
    cfg = server.LanConfig(0, [HOST, "koi.lan"], host="127.0.0.1") if lan else None
    srv = server.make_server("127.0.0.1", 0, lan=cfg)
    for s in (srv, srv.lan_server):
        if s:
            threading.Thread(target=s.serve_forever, args=(0.02,), daemon=True).start()
    return srv


def req(srv, method, path, host=None, body=None, cookie=None, token=None, lan=True):
    s = srv.lan_server if lan else srv
    r = urllib.request.Request(f"http://127.0.0.1:{s.server_address[1]}{path}", method=method,
                               data=json.dumps(body).encode() if body is not None else None)
    if host:
        r.add_header("Host", host)
    if cookie:
        r.add_header("Cookie", cookie)
    if token:
        r.add_header("X-Koi-Token", token)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        with urllib.request.build_opener(NoRedirect).open(r) as resp:
            return resp.status, resp.read().decode(), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers


@pytest.fixture
def srv():
    s = start()
    yield s
    for x in (s, s.lan_server):
        x.shutdown()
        x.server_close()


def pair(srv, code=None):
    code = code or devices.new_pairing_code()
    st, _, h = req(srv, "POST", "/api/pair", HOST, {"code": code})
    return st, (h.get("Set-Cookie") or "")


def test_lan_off_has_no_listener():
    s = start(lan=False)
    assert s.lan_server is None
    s.shutdown(); s.server_close()


def test_wrong_host_403(srv):
    assert req(srv, "GET", "/pair", "evil.example")[0] == 403
    assert req(srv, "POST", "/api/pair", "evil.example", {"code": "x"})[0] == 403
    assert req(srv, "GET", "/pair", HOST)[0] == 200


def test_forged_localhost_host_still_needs_cookie(srv):
    st, _, _ = req(srv, "GET", "/api/overview", "localhost")
    assert st == 403
    assert req(srv, "GET", "/api/overview", HOST)[0] == 401
    assert req(srv, "GET", "/", HOST)[0] == 302


def test_pairing_sets_strict_httponly_cookie_and_code_is_single_use(srv):
    code = devices.new_pairing_code()
    st, ck = pair(srv, code)
    assert st == 200
    assert "HttpOnly" in ck and "SameSite=Strict" in ck and "Max-Age=2592000" in ck and "Secure" not in ck
    assert req(srv, "POST", "/api/pair", HOST, {"code": code})[0] == 403
    cookie = ck.split(";")[0]
    st, body, _ = req(srv, "GET", "/", HOST, cookie=cookie)
    assert st == 200 and srv.koi_token in body
    assert req(srv, "GET", "/api/lan", HOST, cookie=cookie)[0] == 200


def test_expired_code_fails(srv):
    code = devices.new_pairing_code(ttl=-1)
    assert req(srv, "POST", "/api/pair", HOST, {"code": code})[0] == 403


def test_rate_limit(srv):
    for _ in range(5):
        assert req(srv, "POST", "/api/pair", HOST, {"code": "AAAA-AAAA"})[0] == 403
    assert req(srv, "POST", "/api/pair", HOST, {"code": "AAAA-AAAA"})[0] == 429
    assert pair(srv)[0] == 429  # even a good code is refused while locked


def test_post_needs_token_even_with_cookie(srv):
    _, ck = pair(srv)
    cookie = ck.split(";")[0]
    assert req(srv, "POST", "/api/projects/x/ideas", HOST, {"text": "a"}, cookie=cookie)[0] == 403
    assert req(srv, "POST", "/api/projects/x/ideas", HOST, {"text": "a"}, token=srv.koi_token)[0] == 401


def test_revoked_device_401(srv):
    _, ck = pair(srv)
    cookie = ck.split(";")[0]
    assert req(srv, "GET", "/api/lan", HOST, cookie=cookie)[0] == 200
    devices.revoke_all()
    assert req(srv, "GET", "/api/lan", HOST, cookie=cookie)[0] == 401


def test_device_management_local_only(srv):
    _, ck = pair(srv)
    cookie = ck.split(";")[0]
    assert req(srv, "GET", "/api/devices", HOST, cookie=cookie)[0] == 403
    assert req(srv, "POST", "/api/devices/pair-code", HOST, {}, cookie=cookie, token=srv.koi_token)[0] == 403
    # local port: token required, no login
    assert req(srv, "POST", "/api/devices/pair-code", None, {}, lan=False)[0] == 403
    st, body, _ = req(srv, "POST", "/api/devices/pair-code", None, {}, token=srv.koi_token, lan=False)
    assert st == 200 and json.loads(body)["expires_in"] == 300
    st, body, _ = req(srv, "GET", "/api/devices", None, lan=False)
    dev = json.loads(body)["devices"][0]["id"]
    assert req(srv, "POST", f"/api/devices/{dev}/revoke", None, {}, token=srv.koi_token, lan=False)[0] == 200
    assert req(srv, "GET", "/api/lan", None, lan=False)[0] == 200


def test_lan_serves_the_pair_page_and_encoder_from_static_files(srv):
    st, body, h = req(srv, "GET", "/pair", HOST)
    assert st == 200 and "Pair this phone" in body and "text/html" in h["Content-Type"]
    assert f'href="{licence.source_url(__version__)}"' in body and "__SOURCE_URL__" not in body
    st, body, h = req(srv, "GET", "/qr.js", HOST, cookie=None)
    assert st == 401  # the encoder is part of the dashboard: a device cookie is needed on the LAN port
    st, body, h = req(srv, "GET", "/qr.js", None, lan=False)
    assert st == 200 and "KoiQR" in body and "javascript" in h["Content-Type"]
    assert req(srv, "GET", "/app.js", HOST, cookie=None)[0] == 401  # the page script is behind the pairing gate too (T-350)
    st, body, h = req(srv, "GET", "/app.js", None, lan=False)
    assert st == 200 and "function renderBar" in body and "javascript" in h["Content-Type"]


def test_localhost_port_needs_no_login(srv):
    st, body, _ = req(srv, "GET", "/", "localhost", lan=False)
    assert st == 200 and srv.koi_token in body
    assert req(srv, "GET", "/", "evil.example", lan=False)[0] == 403


def test_koi_css_is_served_before_pairing_on_lan_and_on_localhost(srv):
    st, body, h = req(srv, "GET", "/koi.css", HOST, cookie=None)
    assert st == 200 and "text/css" in h["Content-Type"] and "--koi" in body
    st, body, h = req(srv, "GET", "/koi.css", None, lan=False)
    assert st == 200 and "text/css" in h["Content-Type"]
    assert req(srv, "GET", "/koi.css", "evil.example", cookie=None)[0] == 403
