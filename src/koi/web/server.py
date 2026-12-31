"""koi dashboard: a small JSON API plus one static page. Standard library only.

Reads ~/.koi directly (board files, SQLite, run transcripts, state.json written by the supervisor).
Actions that only touch ~/.koi (ideas, pause/resume, retry) happen here. Actions that need the
host (new projects, stopping containers) are queued as requests for the supervisor.

Security: meant to listen on localhost only. Every POST must carry the per-start token that is
embedded in the page (X-Koi-Token), so other sites in your browser can't drive it.
kAI's terminal (a WebSocket) has its own checks: `api_kai.terminal`.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from koi import __version__, licence
from koi.web import assets
from koi.web.common import ApiError, STATIC, load_project
from koi.web.api_board import closed_page, overview, project_detail, ticket_detail
from koi.web.api_activity import actions_view, run_feed, shot_file, shots, transcript
from koi.web.api_gates import gates_view
from koi.web.api_pond import pond_view
from koi.web import api_kai, phone_login
from koi.web.api_proof import proof_file, proof_view
from koi.web.api_actions import device_action, post_action
from koi import __version__, config as config_mod, devices, lan as lan_mod, relogin
from koi.store import Store

MAX_BODY = 64 * 1024
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}  # blocks DNS-rebinding pages from reading the API


def queue_view(project: str | None) -> dict:
    """The project's saved queue snapshot (None before its first tick)."""
    from koi import glance, queue as queue_mod

    if not project:
        names = config_mod.projects()
        if len(names) != 1:
            raise ApiError(400, "project is required")
        project = names[0]
    snap = queue_mod.load(Store(load_project(project).db_path))
    if snap:  # the agents in the words of the top bar and the terminal
        now = snap.setdefault("now", {})
        now["agents"] = glance.agents(now.get("agents_used") or 0, now.get("agents_max"))
    return {"queue": snap}


# --------------------------------------------------------------------- HTTP
GETS = [
    (re.compile(r"/api/kai"), lambda m: api_kai.kai_view()),
    (re.compile(r"/api/actions"), lambda m: actions_view()),
    (re.compile(r"/api/gates"), lambda m: gates_view()),
    (re.compile(r"/api/pond"), lambda m: pond_view()),
    (re.compile(r"/api/overview"), lambda m: overview()),
    (re.compile(r"/api/lan"), lambda m: lan_mod.lan_status(config_mod.load_global())),
    (re.compile(r"/api/devices"), lambda m: {"devices": devices.list_devices(), "logins": relogin.pending()}),
    (re.compile(r"/api/projects/([^/]+)"), lambda m: project_detail(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)"), lambda m: ticket_detail(m.group(1), m.group(2))),
    (re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)/proof"), lambda m: proof_view(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/transcript"), lambda m: transcript(m.group(1), int(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/feed"), lambda m: run_feed(m.group(1), int(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots"), lambda m: shots(m.group(1), int(m.group(2)))),
]


STATIC_OPEN = {"/favicon.svg": ("favicon.svg", "image/svg+xml"), "/icon-180.png": ("icon-180.png", "image/png"),
               "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json")}  # no data in them


CLOSED_PAGE = re.compile(r"/api/projects/([^/]+)/closed")


SHOT_FILE = re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots/([^/]+)")


PROOF_FILE = re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)/proof/([^/]+)")


class LanConfig:
    """Settings of the LAN listener: exact allowed Host values, cookie lifetime, `secure` cookie flag."""

    def __init__(self, port: int, hosts, host: str = "0.0.0.0", ttl_days: float = 30, secure: bool = False,
                 limiter: "devices.RateLimiter | None" = None):
        self.port, self.host, self.ttl_days, self.secure = port, host, ttl_days, secure
        self.hosts = {h.strip().lower() for h in hosts if h and h.strip()}
        self.limiter = limiter or devices.RateLimiter()  # wrong codes
        self.starts = devices.RateLimiter()  # requests to sign in again

    @classmethod
    def from_env(cls) -> "LanConfig | None":
        raw = os.environ.get("KOI_LAN_PORT", "").strip()
        if not raw.isdigit() or int(raw) == 0:
            return None
        days = os.environ.get("KOI_DEVICE_DAYS", "").strip()
        return cls(int(raw), os.environ.get("KOI_LAN_HOSTS", "").split(","),
                   ttl_days=int(days) if days.isdigit() and int(days) > 0 else 30)


def make_handler(token: str, lan: "LanConfig | None" = None):
    # Two listeners share this handler. The LOCAL port (7777, published on 127.0.0.1 only) needs no login but
    # insists on a localhost Host header. The LAN port (7778, published on LAN addresses only) ALWAYS needs a
    # device cookie: Docker hides peer IPs and a LAN attacker can forge `Host: localhost`, so neither can
    # be trusted to tell "local" from "LAN". Which port took the request is the only trustworthy signal.
    class Handler(BaseHTTPRequestHandler):
        server_version = f"koi/{__version__}"

        def log_message(self, fmt, *args):  # quiet: only errors
            pass

        def _send(self, status: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if self._cookie:
                self.send_header("Set-Cookie", self._cookie)
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline';"
                             " img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def _local_host(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ALLOWED_HOSTS

        def _device(self):
            return phone_login.device_of(self.headers.get("Cookie"))

        def _lan_host(self) -> bool:
            return (self.headers.get("Host") or "").strip().lower() in lan.hosts

        def _login(self, path: str) -> None:
            length = self.headers.get("Content-Length") or ""
            raw = self.rfile.read(min(int(length), 4096)) if length.isdecimal() else b""
            status, data, self._cookie = phone_login.post(path, raw, self.client_address[0], lan)
            self._json(status, data)

        _cookie = None

        def _static_open(self, path: str) -> None:
            name, ctype = STATIC_OPEN[path]
            self._send(200, (STATIC / name).read_bytes(), ctype)

        def _gate(self, method: str, path: str) -> bool:
            """True when the request was answered here (host/login rules); False to carry on."""
            if lan is None or not getattr(self.server, "koi_lan", False):
                if not self._local_host():
                    self._json(403, {"error": "open the dashboard via http://localhost"})
                    return True
                return False
            if not self._lan_host():
                self._json(403, {"error": "unknown host"})
                return True
            if method == "GET" and path == "/pair":
                page = (STATIC / "pair.html").read_text(encoding="utf-8")
                page = page.replace("__SOURCE_URL__", licence.source_url(__version__))
                self._send(200, page.encode(), "text/html; charset=utf-8")
                return True
            if method == "GET" and path == "/koi.css":  # static styles, no data: the pair page needs them before pairing
                self._send(200, assets.css_bundle(), "text/css; charset=utf-8")
                return True
            if method == "GET" and path.startswith("/vendor/") and path[len("/vendor/"):] in assets.PAGE_FONTS:
                self._vendor(path)
                return True
            if method == "GET" and path in STATIC_OPEN:  # Add to Home Screen reads these before the login
                self._static_open(path)
                return True
            if method == "POST" and path in phone_login.PATHS:
                self._login(path)
                return True
            if method == "GET" and path == "/api/session":
                self._json(200, phone_login.session(self._device()))
                return True
            if self._device() is None:
                if method == "GET" and path in ("/", "/index.html"):
                    self.send_response(302)
                    self.send_header("Location", "/pair")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self._json(401, {"error": "pair this device first"})
                return True
            if path.startswith("/api/devices"):  # managing devices is local-only
                self._json(403, {"error": "device management is only available on the local port"})
                return True
            if method != "GET" and path == "/api/lan":  # so is opening koi to the network
                self._json(403, {"error": "phone access can only be switched on the local port"})
                return True
            return False

        def _vendor(self, path):
            found = assets.vendor_file(path[len("/vendor/"):])
            if found is None:
                return self._json(404, {"error": "not found"})
            return self._send(200, *found, cache="private, max-age=31536000, immutable")

        def do_GET(self):
            path = urlparse(self.path).path
            if self._gate("GET", path):
                return
            if path == "/api/kai/ws":
                on_lan = getattr(self.server, "koi_lan", False)
                return api_kai.terminal(self, token, (lambda: self._device() is not None) if on_lan else None)
            try:
                if path in ("/", "/index.html"):
                    html = (STATIC / "index.html").read_text().replace("__KOI_TOKEN__", token).replace("__KOI_VERSION__", __version__)
                    return self._send(200, html.encode(), "text/html; charset=utf-8")
                if path.startswith("/vendor/"):  # fixed names only; the page asks with ?v=<version>, so cache for long
                    return self._vendor(path)
                if path in STATIC_OPEN:
                    return self._static_open(path)
                if path == "/koi.css":  # design system stylesheet (after the pairing gate, so LAN devices need a cookie too)
                    return self._send(200, assets.css_bundle(), "text/css; charset=utf-8")
                if path == "/qr.js":  # client-side QR encoder for the Phone access card (no external requests)
                    return self._send(200, (STATIC / "qr.js").read_bytes(), "text/javascript; charset=utf-8")
                if path == "/app.js":  # the page script bundle (static/js/*), after the pairing gate like /qr.js
                    return self._send(200, assets.js_bundle(), "text/javascript; charset=utf-8")
                m = SHOT_FILE.fullmatch(path)
                if m:
                    body, ctype = shot_file(m.group(1), int(m.group(2)), unquote(m.group(3)))
                    return self._send(200, body, ctype)
                m = PROOF_FILE.fullmatch(path)
                if m:
                    body, ctype = proof_file(m.group(1), unquote(m.group(2)), unquote(m.group(3)))
                    return self._send(200, body, ctype)
                if path == "/api/queue":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, queue_view((q.get("project") or [None])[0]))
                m = CLOSED_PAGE.fullmatch(path)
                if m:
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, closed_page(m.group(1), {k: v[0] for k, v in q.items()}))
                for pattern, fn in GETS:
                    m = pattern.fullmatch(path)
                    if m:
                        return self._json(200, fn(m))
                self._json(404, {"error": "not found"})
            except ApiError as e:
                self._json(e.status, {"error": str(e)})
            except Exception as e:
                print(f"[koi dash] GET {path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": f"internal error: {type(e).__name__}: {e}"[:300]})

        def _no_action(self):  # no page changes anything with these methods
            if not self._gate(self.command, urlparse(self.path).path):
                self._json(404, {"error": "not found"})

        do_PUT = do_DELETE = _no_action

        def do_POST(self):
            path = urlparse(self.path).path
            if self._gate("POST", path):
                return
            try:
                if not hmac.compare_digest(self.headers.get("X-Koi-Token", ""), token):
                    raise ApiError(HTTPStatus.FORBIDDEN, "missing or wrong token")
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY:
                    raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too large")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "invalid JSON")
                if not isinstance(body, dict):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "expected a JSON object")
                self._json(200, device_action(path) if path.startswith("/api/devices/")
                           else post_action(path, body))
            except ApiError as e:
                self._json(e.status, {"error": str(e)})
            except (ValueError, KeyError) as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                print(f"[koi dash] POST {path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": f"internal error: {type(e).__name__}: {e}"[:300]})

    return Handler


def make_server(host: str = "127.0.0.1", port: int = 7777, token: str | None = None,
                lan: "LanConfig | None" = None) -> ThreadingHTTPServer:
    """The local server; with `lan`, `server.lan_server` is a second (not yet started) server on the LAN port."""
    token = token or secrets.token_urlsafe(24)
    handler = make_handler(token, lan)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.koi_token = token  # type: ignore[attr-defined]
    server.lan_server = None  # type: ignore[attr-defined]
    if lan is not None:
        try:
            ls = ThreadingHTTPServer((lan.host, lan.port), handler)
        except OSError:
            server.server_close()
            raise
        ls.daemon_threads = True
        ls.koi_lan = True  # type: ignore[attr-defined]
        server.lan_server = ls  # type: ignore[attr-defined]
    return server


def serve(host: str = "127.0.0.1", port: int = 7777) -> None:
    lan = LanConfig.from_env()
    server = make_server(host, port, lan=lan)
    if server.lan_server is not None:
        threading.Thread(target=server.lan_server.serve_forever, daemon=True).start()
        print(f"koi dashboard LAN listener on port {lan.port} (device login)", flush=True)
    print(f"koi dashboard on http://{'localhost' if host in ('0.0.0.0', '127.0.0.1') else host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
