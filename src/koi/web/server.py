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
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from koi.web import assets
from koi.web.common import ApiError, STATIC, _iso_local, _now, _part, _pid_alive, _text, load_project, read_state  # noqa: F401 (re-exported)
from koi.web.api_board import COLUMN_LABELS, DISK_TTL, MERGE_STAGE_LABELS, _clock, _disk_cache, _disk_lock, _paused_digest, _tree_bytes, _waiting_ids, blocked_info, blocked_reason, board_columns, broken_row, disk_usage, merge_stage, overview, project_detail, project_summary, release_info, role_tag, run_row, ticket_detail, ticket_row  # noqa: F401 (re-exported)
from koi.web.api_activity import MAX_SHOTS, SHOT_TYPES, _jobs_engine, _read_snapshot, _shots_dir, actions_view, commit_detail, decisions_view, history, jobs_view, models_view, overhead_view, resolve_action, run_feed, run_job, shot_file, shots, sweeps_view, transcript  # noqa: F401 (re-exported)
from koi.web.api_data import data_view
from koi.web.api_gates import gates_view
from koi.web.api_questions import questions_view
from koi.web import api_kai
from koi.web.api_proof import proof_file, proof_view  # noqa: F401 (re-exported)
from koi.web.api_actions import _kind, _priority, detect_repo, device_action, post_action  # noqa: F401 (re-exported)
from koi.web.api_settings import RESTART_COMMAND, SettingsError, _SKILL_ROLES_PATH, _machine_items, _role_map, _scope_of, _settings_for, _settings_target, _skills_project, save_settings, save_skill_role, settings_view, skills_view  # noqa: F401 (re-exported)
from koi.web.api_mcp_health import mcp_health_view, mcp_test_request  # noqa: F401
from koi.web.api_mcp import _MCP_FIELDS, _mcp_action, _mcp_assign, _mcp_definition, _mcp_own, _mcp_scope, _mcp_secrets, _mcp_users, _mcp_validated, _mcp_write, mcp_action, mcp_view  # noqa: F401 (re-exported)
from koi.web.api_workflow import LEGEND, STAGE_KEYS, _AGENT_ONLY, _derived_kind, _release_block, _role_file, _role_name, _stage_dict, _stage_view, _workflow_state, reset_role, role_diff, role_view, roles_view, save_role, save_workflow, workflow_view  # noqa: F401 (re-exported)
from koi import __version__, devices, lan as lan_mod, config as config_mod, ops  # noqa: F401
from koi.store import Store
from koi.supervisor import state_path  # noqa: F401 (tests read it via server)

MAX_BODY = 64 * 1024
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}  # blocks DNS-rebinding pages from reading the API


def queue_view(project: str | None) -> dict:
    """The project's saved queue snapshot (None before its first tick)."""
    from koi import queue as queue_mod

    if not project:
        names = config_mod.projects()
        if len(names) != 1:
            raise ApiError(400, "project is required")
        project = names[0]
    return {"queue": queue_mod.load(Store(load_project(project).db_path))}


# --------------------------------------------------------------------- HTTP
GETS = [
    (re.compile(r"/api/kai"), lambda m: api_kai.kai_view()),
    (re.compile(r"/api/actions"), lambda m: actions_view()),
    (re.compile(r"/api/questions"), lambda m: questions_view()),
    (re.compile(r"/api/gates"), lambda m: gates_view()),
    (re.compile(r"/api/sweeps"), lambda m: sweeps_view()),
    (re.compile(r"/api/projects/([^/]+)/workflow"), lambda m: workflow_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/roles"), lambda m: roles_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/roles/([^/]+)/diff"), lambda m: role_diff(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/roles/([^/]+)"), lambda m: role_view(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/skills"), lambda m: skills_view(None)),
    (re.compile(r"/api/projects/([^/]+)/skills"), lambda m: skills_view(m.group(1))),
    (re.compile(r"/api/settings"), lambda m: settings_view(None)),
    (re.compile(r"/api/projects/([^/]+)/settings"), lambda m: settings_view(m.group(1))),
    (re.compile(r"/api/overview"), lambda m: overview()),
    (re.compile(r"/api/lan"), lambda m: lan_mod.lan_status(config_mod.load_global())),
    (re.compile(r"/api/devices"), lambda m: {"devices": devices.list_devices()}),
    (re.compile(r"/api/projects/([^/]+)/jobs"), lambda m: jobs_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/models"), lambda m: models_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/overhead"), lambda m: overhead_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)"), lambda m: project_detail(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)"), lambda m: ticket_detail(m.group(1), m.group(2))),
    (re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)/proof"), lambda m: proof_view(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/history"), lambda m: history(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/commits/([^/]+)"), lambda m: commit_detail(m.group(1), m.group(2))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/transcript"), lambda m: transcript(m.group(1), int(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/feed"), lambda m: run_feed(m.group(1), int(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots"), lambda m: shots(m.group(1), int(m.group(2)))),
]


SHOT_FILE = re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots/([^/]+)")


PROOF_FILE = re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)/proof/([^/]+)")


COOKIE = "koi_device"
class LanConfig:
    """Settings of the LAN listener: exact allowed Host values, cookie lifetime, `secure` cookie flag."""

    def __init__(self, port: int, hosts, host: str = "0.0.0.0", ttl_days: float = 30, secure: bool = False,
                 limiter: "devices.RateLimiter | None" = None):
        self.port, self.host, self.ttl_days, self.secure = port, host, ttl_days, secure
        self.hosts = {h.strip().lower() for h in hosts if h and h.strip()}
        self.limiter = limiter or devices.RateLimiter()

    @classmethod
    def from_env(cls) -> "LanConfig | None":
        raw = os.environ.get("KOI_LAN_PORT", "").strip()
        if not raw.isdigit() or int(raw) == 0:
            return None
        days = os.environ.get("KOI_DEVICE_DAYS", "").strip()
        return cls(int(raw), os.environ.get("KOI_LAN_HOSTS", "").split(","),
                   ttl_days=int(days) if days.isdigit() and int(days) > 0 else 30)


MCP_TEST = re.compile(r"/api/mcp/([^/]+)/test")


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
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie") or "")
            except Exception:
                return None
            return devices.check(c[COOKIE].value) if COOKIE in c else None

        def _lan_host(self) -> bool:
            return (self.headers.get("Host") or "").strip().lower() in lan.hosts

        def _pair(self):
            ip = self.client_address[0]
            if lan.limiter.locked(ip):
                return self._json(429, {"error": "too many attempts, try again later"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 4096)) or b"{}") if length else {}
                code = body.get("code") if isinstance(body, dict) else None
                label = body.get("label", "") if isinstance(body, dict) else ""
            except (ValueError, TypeError):
                code = label = None
            res = devices.redeem(code, str(label or ""), ttl_days=lan.ttl_days) if isinstance(code, str) else None
            if res is None:
                lan.limiter.fail(ip)
                return self._json(403, {"error": "invalid or expired code"})
            _id, tok = res
            attrs = f"{COOKIE}={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={int(lan.ttl_days * 86400)}"
            if lan.secure:
                attrs += "; Secure"
            self._cookie = attrs
            self._json(200, {"ok": True})

        _cookie = None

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
                self._send(200, (STATIC / "pair.html").read_bytes(), "text/html; charset=utf-8")
                return True
            if method == "GET" and path == "/koi.css":  # static styles, no data: the pair page needs them before pairing
                self._send(200, assets.css_bundle(), "text/css; charset=utf-8")
                return True
            if method == "POST" and path == "/api/pair":
                self._pair()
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
            return False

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
                    found = assets.vendor_file(path[len("/vendor/"):])
                    if found is None:
                        return self._json(404, {"error": "not found"})
                    return self._send(200, *found, cache="private, max-age=31536000, immutable")
                if path == "/favicon.svg":
                    return self._send(200, (STATIC / "favicon.svg").read_bytes(), "image/svg+xml")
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
                if path == "/api/decisions":
                    q = parse_qs(urlparse(self.path).query)
                    try:
                        lim = int((q.get("limit") or ["30"])[0])
                    except ValueError:
                        lim = 30
                    return self._json(200, decisions_view((q.get("project") or [None])[0], (q.get("ticket") or [None])[0], lim))
                if path == "/api/queue":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, queue_view((q.get("project") or [None])[0]))
                if path == "/api/data":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, data_view((q.get("project") or [""])[0]))
                if path == "/api/mcp/health":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, mcp_health_view((q.get("project") or [None])[0]))
                if path == "/api/mcp":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, mcp_view((q.get("project") or [None])[0]))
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
                q = parse_qs(urlparse(self.path).query)
                if "project" in q and "project" not in body:
                    body["project"] = q["project"][0]
                tm = MCP_TEST.fullmatch(path)
                if tm and self.command == "POST":
                    return self._json(200, mcp_test_request(body.get("project"), unquote(tm.group(1))))
                self._json(200, device_action(path) if path.startswith("/api/devices/")
                           else post_action(path, body, self.command))
            except ApiError as e:
                self._json(e.status, {"error": str(e), **({"errors": e.errors} if e.errors else {})})
            except SettingsError as e:
                self._json(400, {"error": "some settings were not saved", "errors": e.errors})
            except (ValueError, KeyError) as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                print(f"[koi dash] POST {path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": f"internal error: {type(e).__name__}: {e}"[:300]})

    Handler.do_DELETE = Handler.do_POST
    Handler.do_PUT = Handler.do_POST  # same token check and routes: PUT /api/projects/<n>/workflow, .../roles/NAME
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
