"""How a phone gets its login on the LAN port: pair with a code, or sign in again when the browser lost the cookie.

These paths answer without a login, so every try is rate-limited and no answer says which phones are paired.
"""

from __future__ import annotations

import json
import time
from http.cookies import SimpleCookie

from koi import devices, fixed_values, relogin

COOKIE = "koi_device"
PATHS = ("/api/pair", "/api/relogin", "/api/relogin/code")
_LATER = (429, {"error": "too many attempts, try again later"}, None)


def device_of(cookie_header: str | None) -> dict | None:
    """The paired device whose token the request's cookie holds."""
    c = SimpleCookie()
    try:
        c.load(cookie_header or "")
    except Exception:
        return None
    return devices.check(c[COOKIE].value) if COOKIE in c else None


def cookie(token: str, seconds: float, secure: bool) -> str:
    return (f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max(0, int(seconds))}"
            + ("; Secure" if secure else ""))


def session(device: dict | None) -> dict:
    """GET /api/session: whether the browser still sends the login, and the id a phone keeps to sign in again by."""
    if device is None:
        return {"signed_in": False}
    return {"signed_in": True, "device": device["id"], "name": device["label"] or ""}


def post(path: str, raw: bytes, ip: str, lan) -> tuple[int, dict, str | None]:
    """(status, answer, Set-Cookie) of a POST to one of PATHS. `lan` is the server's LanConfig."""
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}

    def field(name: str) -> str:
        value = body.get(name)
        return value if isinstance(value, str) else ""

    if path == "/api/relogin":
        if lan.starts.locked(ip):
            return _LATER
        lan.starts.fail(ip)  # every request counts: each one shows a code to the owner
        return 200, {"request": relogin.start(field("device"), field("name")), "expires_in": relogin.TTL}, None
    if lan.limiter.locked(ip):
        return _LATER
    if path == "/api/pair":
        res = devices.redeem(field("code"), field("label"))
        found = res and (res[0], res[1], fixed_values.DEVICE_DAYS * 86400)
    else:
        again = relogin.finish(field("request"), field("code"))
        found = again and (again[0]["id"], again[1], again[0]["expires"] - time.time())
    if not found:
        lan.limiter.fail(ip)
        return 403, {"error": "invalid or expired code"}, None
    device, token, seconds = found
    return 200, {"ok": True, "device": device}, cookie(token, seconds, lan.secure)
