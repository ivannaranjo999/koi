"""A paired phone whose browser lost the cookie signs in again with a short code (T-296)."""

import json
import re
import stat

import pytest

from koi import devices, paths, relogin
from koi.notify import Notifier
from koi.web import phone_login, server
from tests.test_web_lan import HOST, req, srv  # noqa: F401


def paired(label="Anna's phone", now=None, **kw):
    return devices.redeem(devices.new_pairing_code(now=now), label, now, **kw)


def test_code_signs_the_same_device_in_and_ends_the_old_token():
    did, old = paired(now=1000, ttl_days=2)
    key = relogin.start(did, now=2000)
    (r,) = relogin.pending(2000)
    dev, new = relogin.finish(key, f"{r['code'][:3]} {r['code'][3:]}", 2001)
    assert dev["id"] == did and dev["expires"] == 1000 + 2 * 86400  # no longer than the pairing allowed
    assert devices.check(old, 2002) is None and devices.check(new, 2002)["id"] == did
    assert len(devices.list_devices(2002)) == 1
    assert relogin.finish(key, r["code"], 2003) is None and relogin.pending(2003) == []


def test_name_finds_the_phone_only_when_it_is_the_only_one():
    did, _ = paired("Anna's phone")
    relogin.start(name=" anna's PHONE ")
    assert [r["device"] for r in relogin.pending()] == [did]
    paired("Anna's phone")
    paired("")
    for name in ("Anna's phone", "", "  ", "nobody"):
        paths.logins_file().unlink(missing_ok=True)
        assert relogin.start(name=name) and relogin.pending() == []


def test_the_code_is_useless_without_the_key_of_the_phone_that_asked():
    did, _ = paired()
    relogin.start(did)
    code = relogin.pending()[0]["code"]
    assert relogin.finish("another key", code) is None
    assert relogin.finish(relogin.start("unknown"), code) is None


def test_revoked_or_expired_device_cannot_sign_in_again():
    did, _ = paired()
    key = relogin.start(did)
    code = relogin.pending()[0]["code"]
    devices.revoke(did)
    assert relogin.pending() == [] and relogin.finish(key, code) is None
    relogin.start(did)
    assert relogin.pending() == [] and devices.list_devices() == []
    did, _ = paired(now=0, ttl_days=1)
    key = relogin.start(did, now=86399)
    code = relogin.pending(86399)[0]["code"]
    assert relogin.finish(key, code, 86401) is None


def test_a_revoked_id_never_finds_another_phone_by_name():
    gone, _ = paired("Old phone")
    paired("Anna's phone")
    devices.revoke(gone)
    assert relogin.start(gone, "Anna's phone") and relogin.pending() == []


def test_code_expires_and_dies_after_five_wrong_tries():
    did, _ = paired(now=1000)
    key = relogin.start(did, now=1000)
    code = relogin.pending(1000)[0]["code"]
    assert relogin.pending(1301) == [] and relogin.finish(key, code, 1301) is None
    key = relogin.start(did, now=2000)
    code = relogin.pending(2000)[0]["code"]
    for _ in range(relogin.MAX_TRIES):
        assert relogin.finish(key, "", 2001) is None
    assert relogin.finish(key, code, 2002) is None


def test_file_is_private_and_a_damaged_one_is_empty():
    did, _ = paired()
    key = relogin.start(did)
    f = paths.logins_file()
    assert stat.S_IMODE(f.stat().st_mode) == 0o600 and key not in f.read_text()
    for text in ("{no", "[]", '{"requests": [1, {"expires": "x"}]}'):
        f.write_text(text)
        assert relogin.pending() == []


def test_text_has_no_control_characters():
    did, _ = paired("a\x1b[31mb\n")
    relogin.start(did)
    assert relogin.pending()[0]["text"].startswith("a[31mb wants to sign in again: type ")


# ---------------------------------------------------------------- HTTP
@pytest.mark.parametrize("secure", [False, True])
def test_cookie_attributes(secure):
    parts = phone_login.cookie("tok", 60.9, secure).split("; ")
    assert parts[:5] == ["koi_device=tok", "HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=60"]
    assert parts[5:] == (["Secure"] if secure else [])


def test_sign_in_again_over_http(srv):  # noqa: F811
    did, old = paired()
    st, body, h = req(srv, "POST", "/api/relogin", HOST, {"device": did})
    assert st == 200 and "Set-Cookie" not in h
    shown = json.loads(req(srv, "GET", "/api/devices", None, lan=False)[1])["logins"][0]
    assert shown["code"] not in body
    assert sorted(shown) == ["code", "device", "id", "text"]  # no epoch time for the browser to format
    key = json.loads(body)["request"]
    assert req(srv, "POST", "/api/relogin/code", HOST, {"request": key, "code": "x"})[0] == 403
    st, _, h = req(srv, "POST", "/api/relogin/code", HOST, {"request": key, "code": shown["code"]})
    ck = h["Set-Cookie"]
    assert st == 200 and "HttpOnly" in ck and "SameSite=Strict" in ck
    assert 0 < int(re.search(r"Max-Age=(\d+)", ck)[1]) <= 30 * 86400
    cookie = ck.split(";")[0]
    assert req(srv, "GET", "/api/lan", HOST, cookie=cookie)[0] == 200
    assert req(srv, "GET", "/api/lan", HOST, cookie=f"koi_device={old}")[0] == 401
    assert req(srv, "GET", "/api/devices", HOST, cookie=cookie)[0] == 403  # the codes stay on the computer


def test_the_answer_does_not_tell_which_phones_are_paired(srv):  # noqa: F811
    did, _ = paired()
    answers = [req(srv, "POST", "/api/relogin", HOST, b) for b in ({"device": did}, {"device": "ffffffff"}, {}, {"name": 5}, [1])]
    assert {a[0] for a in answers} == {200}
    assert {tuple(sorted(json.loads(a[1]))) for a in answers} == {("expires_in", "request")}
    assert req(srv, "POST", "/api/relogin", HOST, {"device": did})[0] == 429  # each request costs one of five
    assert req(srv, "POST", "/api/relogin", "evil.example", {"device": did})[0] == 403


def test_wrong_codes_are_rate_limited(srv):  # noqa: F811
    for _ in range(5):
        assert req(srv, "POST", "/api/relogin/code", HOST, {"request": "x", "code": "1"})[0] == 403
    assert req(srv, "POST", "/api/relogin/code", HOST, {"request": "x", "code": "1"})[0] == 429


def test_session_says_whether_the_login_arrived(srv):  # noqa: F811
    did, tok = paired()
    assert json.loads(req(srv, "GET", "/api/session", HOST)[1]) == {"signed_in": False}
    s = json.loads(req(srv, "GET", "/api/session", HOST, cookie=f"{phone_login.COOKIE}={tok}")[1])
    assert s == {"signed_in": True, "device": did, "name": "Anna's phone"}
    devices.revoke(did)
    assert json.loads(req(srv, "GET", "/api/session", HOST, cookie=f"{phone_login.COOKIE}={tok}")[1]) == {"signed_in": False}


def test_home_screen_files_need_no_login(srv):  # noqa: F811
    st, body, h = req(srv, "GET", "/manifest.webmanifest", HOST)
    assert st == 200 and json.loads(body)["display"] == "standalone" and "manifest+json" in h["Content-Type"]
    for icon in json.loads(body)["icons"]:
        assert icon["src"] in server.STATIC_OPEN
    page = req(srv, "GET", "/pair", HOST)[1]
    assert "manifest.webmanifest" in page and "Brave" in page and "Add to Home Screen" in page


# ---------------------------------------------------------------- where the code is shown
def test_telegram_gets_each_code_once_per_chat_and_the_event_log_never(monkeypatch):
    sent, events = [], []

    class Log:
        def event(self, *a):
            events.append(a)

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setattr(Notifier, "_send", lambda self, chat, text: sent.append((chat, text)))
    bots = [Notifier(Log(), [1, 2]), Notifier(Log(), [2, 3])]
    teller = relogin.Teller()
    teller.tick(bots)
    assert sent == []
    did, _ = paired()
    relogin.start(did)
    teller.tick(bots)
    teller.tick(bots)
    code = relogin.pending()[0]["code"]
    assert [c for c, _ in sent] == [1, 2, 3] and all(f"{code[:3]} {code[3:]}" in t for _, t in sent)
    assert events == []
    relogin.start(did)
    teller.tick(bots)
    assert len(sent) == 6
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    relogin.start(did)
    teller.tick(bots)
    assert len(sent) == 6


def test_koi_status_shows_the_code():
    from koi.views import status

    did, _ = paired()
    relogin.start(did)
    r = relogin.pending()[0]
    assert r["code"][:3] + " " + r["code"][3:] in " ".join(status.sign_ins())
