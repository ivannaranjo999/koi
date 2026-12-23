"""kAI in the dashboard: state, start requests and the terminal's access rules (T-454)."""

import datetime as dt
import json
import os
import socket
import threading
import time

import pytest

from koi import devices, paths
from koi.kai import container, requests
from koi.supervisor import requests_dir
from koi.web import api_kai
from test_supervisor_web import home, supervisor  # noqa: F401 (fixture)
from test_web_lan import HOST, pair, req, start


@pytest.fixture
def sock(tmp_path, monkeypatch):
    path = tmp_path / "run" / "term.sock"
    path.parent.mkdir()
    monkeypatch.setenv("KOI_KAI_SOCKET", str(path))
    return path


KEY = "dGhlIHNhbXBsZSBub25jZQ=="


class FakeTerm:
    """A unix-socket server that accepts every upgrade and echoes raw bytes; keeps the requests it got."""

    def __init__(self, path, answer=b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\nhello"):
        self.answer, self.requests, self.open = answer, [], 0
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(str(path))
        self.listener.listen(20)
        threading.Thread(target=self._serve, daemon=True).start()

    def stop(self):
        self.listener.shutdown(socket.SHUT_RDWR)  # close() alone leaves a waiting accept() listening
        self.listener.close()

    def _serve(self):
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._talk, args=(conn,), daemon=True).start()

    def _talk(self, conn):
        with conn:
            head = b""
            while b"\r\n\r\n" not in head:
                data = conn.recv(4096)
                if not data:
                    return  # only a check whether the socket accepts
                head += data
            self.requests.append(head.decode())
            conn.sendall(self.answer)
            self.open += 1
            try:
                while data := conn.recv(4096):
                    if data == b"quit":
                        conn.sendall(b"bye")
                        return
                    conn.sendall(data)
            except OSError:
                pass
            finally:
                self.open -= 1


@pytest.fixture
def term(sock):
    t = FakeTerm(sock)
    yield t
    t.stop()


@pytest.fixture
def srv(home):  # noqa: F811
    s = start()
    yield s
    for x in (s, s.lan_server):
        x.shutdown()
        x.server_close()


def connect(srv, lan=False, **change):
    """Send an upgrade request: (socket, status, head, first bytes). A header set to None is left out."""
    port = (srv.lan_server if lan else srv).server_address[1]
    host = change.pop("host", HOST if lan else f"localhost:{port}")
    headers = {"Host": host, "Origin": f"http://{host}", "Upgrade": "websocket", "Connection": "keep-alive, Upgrade",
               "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": KEY,
               "Sec-WebSocket-Protocol": f"koi-kai, {srv.koi_token}"}
    headers.update({k.replace("_", "-"): v for k, v in change.items()})
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    lines = [f"{k}: {v}" for k, v in headers.items() if v is not None]
    s.sendall(("GET /api/kai/ws HTTP/1.1\r\n" + "\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
    data = b""
    while b"\r\n\r\n" not in data:
        data += s.recv(4096)
    head, _, rest = data.partition(b"\r\n\r\n")
    return s, int(head.split(b" ")[1]), head.decode(), rest


def status(srv, **kw):
    s, code, _, _ = connect(srv, **kw)
    s.close()
    return code


def receive(s, wanted):
    data = b""
    while wanted not in data:
        more = s.recv(4096)
        assert more, data
        data += more
    return data


def wait_for(check, seconds=5):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def write_state(running=True, age=0):
    paths.state_json().parent.mkdir(parents=True, exist_ok=True)
    updated = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age)
    paths.state_json().write_text(json.dumps(
        {"supervisor": {"running": running, "updated": updated.isoformat()}, "projects": {}}))


def set_status(state, message="", minutes=0):
    requests.write_status(state, message)
    data = json.loads(paths.kai_status_json().read_text())
    data["updated"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).isoformat()
    paths.kai_status_json().write_text(json.dumps(data))


def queued():
    return list(requests_dir().glob("*-kai_start.json"))


def view(srv):
    code, body, _ = req(srv, "GET", "/api/kai", lan=False)
    assert code == 200
    return json.loads(body)


def open_kai(srv, token=None):
    code, body, _ = req(srv, "POST", "/api/kai/open", body={}, token=token or srv.koi_token, lan=False)
    return code, json.loads(body)


# --------------------------------------------------------------- terminal
def test_echo_locally_without_passing_secrets_on(srv, term):
    s, code, head, first = connect(srv, Cookie="koi_device=abc")
    assert code == 101 and head.startswith("HTTP/1.1 101")
    assert "Sec-WebSocket-Protocol: koi-kai" in head.split("\r\n") and srv.koi_token not in head
    if not first.endswith(b"hello"):
        receive(s, b"hello")  # bytes that came with the answer are not lost
    blob = os.urandom(300_000)
    threading.Thread(target=s.sendall, args=(blob,), daemon=True).start()
    got = b""
    while len(got) < len(blob):
        got += s.recv(65536)
    assert got == blob
    sent = term.requests[0]
    assert KEY in sent and srv.koi_token not in sent and "ookie" not in sent and "rigin" not in sent
    s.close()
    wait_for(lambda: term.open == 0)


def test_last_bytes_arrive_when_the_terminal_ends(srv, term):
    s, *_ = connect(srv)
    s.sendall(b"quit")
    receive(s, b"bye")
    assert s.recv(10) == b""


@pytest.mark.parametrize("change", [
    {"Origin": None}, {"Origin": "null"}, {"Origin": "http://evil.example"}, {"Origin": "http://localhost:1"},
    {"Origin": "http://[bad"},
    {"Sec_WebSocket_Protocol": None}, {"Sec_WebSocket_Protocol": "koi-kai"},
    {"Sec_WebSocket_Protocol": "koi-kai, wrong"}, {"Sec_WebSocket_Protocol": "koi-kai, \xe9"},
    {"host": "evil.example"},  # with an Origin that fits, as in DNS rebinding
])
def test_403(srv, term, change):
    assert status(srv, **change) == 403
    assert not term.requests


def test_not_a_websocket_request(srv, term):
    assert status(srv, Upgrade=None) == 426
    assert status(srv, Sec_WebSocket_Version="8") == 426
    assert status(srv, Sec_WebSocket_Key="short") == 400
    assert not term.requests


def test_lan_needs_a_device_and_ends_when_it_is_revoked(srv, term, monkeypatch):
    monkeypatch.setattr(api_kai, "RECHECK_SECONDS", 0.05)
    assert status(srv, lan=True) == 401
    assert status(srv, lan=True, Cookie="koi_device=wrong") == 401
    cookie = pair(srv)[1].split(";")[0]
    assert status(srv, lan=True, Cookie=cookie, Origin="http://evil.example") == 403
    assert status(srv, lan=True, Cookie=cookie, host="localhost") == 403
    s, code, _, first = connect(srv, lan=True, Cookie=cookie)
    assert code == 101
    if b"hello" not in first:
        receive(s, b"hello")
    time.sleep(0.2)  # several checks pass while the device is valid
    s.sendall(b"still here")
    receive(s, b"still here")
    assert devices.revoke_all() == 1
    assert s.recv(10) == b""
    wait_for(lambda: term.open == 0)


def test_expired_device_is_cut(srv, term, monkeypatch):
    monkeypatch.setattr(api_kai, "RECHECK_SECONDS", 0.05)
    cookie = pair(srv)[1].split(";")[0]
    s, code, *_ = connect(srv, lan=True, Cookie=cookie)
    assert code == 101
    data = json.loads(paths.devices_file().read_text())
    data["devices"][0]["expires"] = time.time() - 1
    paths.devices_file().write_text(json.dumps(data))
    while s.recv(100):
        pass


def test_at_most_eight_terminals_and_slots_come_back(srv, term, monkeypatch):
    monkeypatch.setattr(api_kai, "_slots", threading.BoundedSemaphore(api_kai.MAX_TERMINALS))
    all_open = [connect(srv) for _ in range(8)]
    assert [c[1] for c in all_open] == [101] * 8
    assert status(srv) == 503
    for c in all_open:
        c[0].close()
    wait_for(lambda: status(srv) == 101)


def test_silent_browser_is_dropped(srv, term, monkeypatch):
    monkeypatch.setattr(api_kai, "SILENT_SECONDS", 0.2)
    s, code, *_ = connect(srv)
    assert code == 101
    while s.recv(100):
        pass


@pytest.mark.parametrize("answer, code", [
    (b"HTTP/1.1 503 Service Unavailable\r\n\r\n", 503), (b"HTTP/1.1 400 Bad Request\r\n\r\n", 502), (b"\r\n\r\n", 502)])
def test_terminal_server_refuses(srv, sock, answer, code):
    t = FakeTerm(sock, answer)
    assert status(srv) == code
    t.stop()


def test_no_terminal_server_and_nothing_secret_is_printed(srv, sock, capfd):
    assert status(srv) == 503
    t = FakeTerm(sock)
    s, *_ = connect(srv, Cookie="koi_device=cookie-value")
    s.sendall(b"terminal-content")
    receive(s, b"terminal-content")
    s.close()
    assert status(srv, Sec_WebSocket_Protocol="koi-kai, guess") == 403
    t.stop()
    out = "".join(capfd.readouterr())
    assert not [x for x in (srv.koi_token, "cookie-value", "terminal-content", "guess") if x in out]


# ------------------------------------------------------------------ state
def test_states(srv, sock):
    assert view(srv) == {"state": "stopped", "message": "koi is stopped: run `koi up` or `koi chat`"}
    write_state()
    assert view(srv) == {"state": "stopped", "message": "kAI is not running"}
    set_status("starting", "building")
    assert view(srv) == {"state": "starting", "message": "building"}
    set_status("starting", "building", minutes=16)
    assert view(srv)["state"] == "error" and "15 minutes" in view(srv)["message"]
    set_status("error", "no login")
    assert view(srv) == {"state": "error", "message": "no login"}
    set_status("started")
    assert view(srv)["state"] == "starting"  # the terminal server needs a moment
    set_status("started", minutes=5)
    assert view(srv)["state"] == "stopped"
    paths.kai_status_json().write_text("[]")
    assert view(srv)["state"] == "stopped"
    t = FakeTerm(sock)
    assert view(srv) == {"state": "ready", "message": ""}
    t.stop()
    assert view(srv)["state"] == "stopped"  # a socket file left behind is not enough


def test_unavailable_without_the_volume(srv, tmp_path, monkeypatch):
    write_state()
    monkeypatch.setenv("KOI_KAI_SOCKET", str(tmp_path / "missing" / "term.sock"))
    assert view(srv)["state"] == "unavailable" and "koi chat" in view(srv)["message"]
    assert open_kai(srv)[1]["state"] == "unavailable"
    assert not queued()


def test_open_queues_one_request(srv, sock):
    assert open_kai(srv)[1]["message"].startswith("koi is stopped")
    assert not queued()
    write_state()
    assert open_kai(srv, token="wrong")[0] == 403 and not queued()
    assert open_kai(srv) == (200, {"state": "starting", "message": "starting kAI"})
    assert open_kai(srv)[1]["state"] == "starting"
    assert len(queued()) == 1


def test_open_refreshes_a_running_kai(srv, term):
    write_state()
    assert open_kai(srv)[1]["state"] == "ready"
    assert len(queued()) == 1


def test_page_may_open_a_same_origin_websocket(srv):
    assert "connect-src 'self'" in req(srv, "GET", "/", lan=False)[2]["Content-Security-Policy"]


# ------------------------------------------------------------- supervisor
def finish():
    requests._thread.join(5)
    assert not requests._thread.is_alive()


def test_kai_start_does_not_block_the_tick(home, monkeypatch):  # noqa: F811
    go, calls = threading.Event(), []

    def ensure(building):
        calls.append(1)
        building()
        assert go.wait(10)

    monkeypatch.setattr(container, "ensure", ensure)
    sup, _ = supervisor()
    try:
        for _ in range(2):  # the second request finds the first start still running
            api_kai.submit_request("kai_start")
            sup.tick()
            assert not queued()
        wait_for(lambda: "few minutes" in requests.read_status()[1])
        assert requests.read_status()[0] == "starting" and len(calls) == 1
    finally:
        go.set()
    finish()
    assert requests.read_status()[0] == "started"


def test_failed_start_is_reported_without_secrets(home, monkeypatch, capfd):  # noqa: F811
    paths.secrets_env().write_text("CLAUDE_CODE_OAUTH_TOKEN=sk-very-secret\n")

    def ensure(building):
        raise RuntimeError("could not start kAI: bad sk-very-secret")

    monkeypatch.setattr(container, "ensure", ensure)
    requests.start()
    finish()
    assert requests.read_status()[:2] == ("error", "could not start kAI: bad ***")
    assert "sk-very-secret" not in "".join(capfd.readouterr())
