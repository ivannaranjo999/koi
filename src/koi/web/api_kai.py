"""kAI in the dashboard: its state, starting it, and the browser's way to its terminal.

`terminal()` is the only door to a shell-like session, so it checks who asks (docs/dashboard.md, "Who can open
kAI's terminal") and then copies bytes. The protocol inside belongs to `koi.kai.term`. Nothing here logs a token,
a cookie or terminal content.
"""
from __future__ import annotations

import datetime as dt
import hmac
import os
import re
import socket
import threading
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from koi.kai import requests
from koi.kai.term import SOCKET
from koi.supervisor_parts.state_file import submit_request
from koi.web import common
from koi.web.common import ApiError

PROTOCOL = "koi-kai"
MAX_TERMINALS = 8
RECHECK_SECONDS = 3  # how often an open terminal's device is checked again
SILENT_SECONDS = 90  # term.py pings every 30 s and browsers answer, so a silent browser is gone
CLOSING_SECONDS = 2  # for the last bytes (a close frame) after one side ended
CONNECT_SECONDS = 10
CHUNK = 64 * 1024
MAX_HEAD = 16 * 1024
SETTLING = dt.timedelta(seconds=30)  # from the container's start to its terminal server
WS_KEY = re.compile(r"[A-Za-z0-9+/]{22}==")

_open_lock = threading.Lock()
_slots = threading.BoundedSemaphore(MAX_TERMINALS)


def socket_path() -> str:
    return os.environ.get("KOI_KAI_SOCKET") or SOCKET


# ------------------------------------------------------------------ state
def _connect(timeout: float) -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(socket_path())
    except BaseException:
        s.close()
        raise
    return s


def _accepts() -> bool:
    try:
        _connect(2).close()
        return True
    except OSError:
        return False


def _koi_runs() -> bool:
    return bool(common.read_state()["supervisor"].get("running"))


def kai_view() -> dict:
    """`{state, message}`: ready, starting, stopped, error or unavailable."""
    def view(state: str, message: str = "") -> dict:
        return {"state": state, "message": message}

    if not Path(socket_path()).parent.is_dir():
        return view("unavailable", "this dashboard cannot reach kAI's terminal: use `koi chat`")
    if _accepts():
        return view("ready")
    if not _koi_runs():
        return view("stopped", "koi is stopped: run `koi up` or `koi chat`")
    if requests.pending():
        busy = common.read_state()["supervisor"].get("activity")  # koi takes requests between its steps
        return view("starting", f"koi is busy ({busy}); kAI starts after that" if busy else "starting kAI")
    state, message, age = requests.read_status()
    if state == "starting":
        if age < requests.STALE:
            return view("starting", message)
        return view("error", "kAI did not start within 15 minutes: try again, or run `koi chat` to see why")
    if state == "error":
        return view("error", message)
    if state == "started" and age < SETTLING:
        return view("starting", "waiting for kAI's terminal")
    return view("stopped", "kAI is not running")


def open_kai() -> dict:
    """Ask the supervisor for kAI, also when it already runs: it may have old code or miss a new project."""
    with _open_lock:
        if kai_view()["state"] != "unavailable" and _koi_runs() and not requests.pending():
            submit_request(requests.KIND)
    return kai_view()


# --------------------------------------------------------------- terminal
def _tokens(headers, name: str) -> list[str]:
    return [t.strip() for t in ",".join(headers.get_all(name) or []).split(",") if t.strip()]


def _check(headers, token: str) -> str:
    """The WebSocket key of a request that may have a terminal; ApiError for any other."""
    # Browsers let any site open a WebSocket to localhost and send the cookies along; only Origin tells them apart.
    host = (headers.get("Host") or "").strip().lower()
    try:
        origin = urlsplit((headers.get("Origin") or "").strip().lower())
    except ValueError:
        origin = urlsplit("")
    if not host or origin.scheme not in ("http", "https") or origin.netloc != host:
        raise ApiError(HTTPStatus.FORBIDDEN, "open the terminal from the dashboard's own page")
    offered = _tokens(headers, "Sec-WebSocket-Protocol")
    if len(offered) != 2 or offered[0] != PROTOCOL or not hmac.compare_digest(offered[1].encode(), token.encode()):
        raise ApiError(HTTPStatus.FORBIDDEN, "missing or wrong token")
    if "websocket" not in [t.lower() for t in _tokens(headers, "Upgrade")] \
            or headers.get("Sec-WebSocket-Version") != "13":
        raise ApiError(HTTPStatus.UPGRADE_REQUIRED, "expected a WebSocket request")
    key = (headers.get("Sec-WebSocket-Key") or "").strip()
    if not WS_KEY.fullmatch(key):
        raise ApiError(HTTPStatus.BAD_REQUEST, "invalid WebSocket key")
    return key


def _upgrade(upstream: socket.socket, key: str) -> bytes:
    """Ask the terminal server for a WebSocket. Returns the answer for the browser and any bytes after it.
    The request is written anew, so no cookie, token or other header of the browser gets into the container."""
    upstream.sendall((f"GET / HTTP/1.1\r\nHost: {PROTOCOL}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {key}\r\n\r\n").encode())
    data = b""
    while b"\r\n\r\n" not in data:
        more = upstream.recv(CHUNK)
        if not more or len(data) > MAX_HEAD:
            raise ApiError(HTTPStatus.BAD_GATEWAY, "kAI's terminal did not answer")
        data += more
    head, _, rest = data.partition(b"\r\n\r\n")
    status = head.split(b"\r\n")[0].split(b" ")
    if len(status) < 2 or status[1] != b"101":
        if status[1:2] == [b"503"]:
            raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "too many open terminals")
        raise ApiError(HTTPStatus.BAD_GATEWAY, "kAI's terminal refused the connection")
    return head + f"\r\nSec-WebSocket-Protocol: {PROTOCOL}\r\n\r\n".encode() + rest


def _shut(s: socket.socket, how: int) -> None:
    try:
        s.shutdown(how)
    except OSError:  # already gone
        pass


def _copy(read: Callable[[int], bytes], to: socket.socket, ended: threading.Event) -> None:
    """Copy until either side is gone, then tell `to` that nothing more comes."""
    try:
        while data := read(CHUNK):
            to.sendall(data)
    except (OSError, ValueError):  # ValueError: the file was closed
        pass
    finally:
        _shut(to, socket.SHUT_WR)
        ended.set()


def _relay(browser: socket.socket, read: Callable[[int], bytes], upstream: socket.socket,
           allowed: Callable[[], bool] | None) -> None:
    """Copy both ways until one side ends, or until `allowed()` says no."""
    ended = threading.Event()
    copies = [threading.Thread(target=_copy, args=args, daemon=True, name="koi-kai-terminal")
              for args in ((read, upstream, ended), (upstream.recv, browser, ended))]
    try:
        for t in copies:
            t.start()
        while not ended.wait(RECHECK_SECONDS if allowed else None):
            if not allowed():
                return
        for t in copies:
            t.join(CLOSING_SECONDS)
    finally:
        for s in (browser, upstream):
            _shut(s, socket.SHUT_RDWR)  # also wakes a copy that still waits
        for t in copies:
            if t.ident:
                t.join()


def terminal(handler, token: str, allowed: Callable[[], bool] | None) -> None:
    """`GET /api/kai/ws`, after the handler's host and device check. `allowed` repeats the device check."""
    handler.close_connection = True
    try:
        key = _check(handler.headers, token)
        if not _slots.acquire(blocking=False):
            raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "too many open terminals")
    except ApiError as e:
        return handler._json(e.status, {"error": str(e)})
    try:
        try:
            upstream = _connect(CONNECT_SECONDS)
        except OSError:
            return handler._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "kAI is not running"})
        with upstream:
            try:
                answer = _upgrade(upstream, key)
            except ApiError as e:
                return handler._json(e.status, {"error": str(e)})
            except OSError:
                return handler._json(HTTPStatus.BAD_GATEWAY, {"error": "kAI's terminal did not answer"})
            upstream.settimeout(None)
            handler.connection.settimeout(SILENT_SECONDS)
            try:
                handler.connection.sendall(answer)
            except OSError:
                return
            _relay(handler.connection, handler.rfile.read1, upstream, allowed)
    finally:
        _slots.release()
