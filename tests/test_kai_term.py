"""kAI's terminal server on a temporary unix socket with a real pty (T-453)."""

import asyncio
import gc
import json
import os
import socket
import stat
import struct

import pytest

from koi.kai import term, ws
from test_kai_ws import REQUEST, client

SH = ("sh",)


def quick(command=SH, **kw):
    return term.Server(**{"command": command, "ready": None, **kw})


class Browser:
    """The client side: sends masked frames, collects terminal output."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.output = b""
        self.pings = 0

    @classmethod
    async def open(cls, path, request=REQUEST):
        browser = cls(*await asyncio.open_unix_connection(path))
        browser.writer.write(request.encode())
        browser.status = (await browser.reader.readuntil(b"\r\n\r\n")).split(b" ")[1]
        return browser

    def send(self, opcode, payload=b""):
        self.writer.write(client(opcode, payload))

    def type(self, text):
        self.send(ws.BINARY, text.encode())

    def resize(self, cols, rows):
        self.send(ws.TEXT, json.dumps({"type": "resize", "cols": cols, "rows": rows}).encode())

    async def frame(self):
        first, size = await self.reader.readexactly(2)
        if size >= 126:
            size = int.from_bytes(await self.reader.readexactly(2 if size == 126 else 8), "big")
        return first & 0x0F, await self.reader.readexactly(size)

    async def until(self, wanted):
        """Read until the output holds `wanted`, then forget the output up to there."""
        while wanted.encode() not in self.output:
            opcode, data = await self.frame()
            assert opcode in (ws.BINARY, ws.PING), (opcode, data, self.output)
            self.pings += opcode == ws.PING
            self.output += data if opcode == ws.BINARY else b""
        before, _, self.output = self.output.partition(wanted.encode())
        return before.decode()

    async def closed(self):
        """(code, reason) of the server's close frame; checks that the connection ends after it."""
        while (got := await self.frame())[0] != ws.CLOSE:
            pass
        assert await self.reader.read() == b""
        return int.from_bytes(got[1][:2], "big"), got[1][2:].decode()

    async def leave(self):
        self.writer.close()
        await self.writer.wait_closed()


def fds():
    return set(os.listdir("/proc/self/fd"))


def no_children():
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return True
    return False


async def eventually(check):
    while not check():
        await asyncio.sleep(0.02)


@pytest.fixture
def run(tmp_path):
    """Run `scenario(path)` against a server, then check that nothing of it is left."""
    def go(scenario, server=None):
        server = server or quick()
        path = str(tmp_path / "term.sock")

        async def everything():
            sockets = await server.listen(path)
            gc.collect()  # files that earlier tests left open are closed now, not during the scenario
            before = fds()
            await scenario(path)
            await eventually(lambda: not server.open)
            await eventually(lambda: fds() <= before)
            assert no_children()
            sockets.close()

        asyncio.run(asyncio.wait_for(everything(), 30))
    return go


def test_echo_utf8_and_emoji(run):
    async def scenario(path):
        b = await Browser.open(path)
        assert b.status == b"101"
        b.type("stty -echo; echo rea''dy\n")
        await b.until("ready")
        text = "é ñ 漢字 😀👩‍👩‍👧 "
        b.type(f"printf '%s|end' '{text}'\n")
        assert text in await b.until("|end")
        await b.leave()
    run(scenario)


def test_raw_bytes_are_not_changed(run):
    async def scenario(path):
        b = await Browser.open(path)
        while len(b.output) < 4:
            b.output += (await b.frame())[1]
        assert b.output == b"\xff\xfe\x00\xf0"
        await b.leave()
    run(scenario, quick(("sh", "-c", r"stty raw; printf '\377\376\000\360'; exec cat")))


def test_resize_reaches_the_terminal(run):
    async def scenario(path):
        b = await Browser.open(path)
        b.type("stty -echo; stty size\n")
        await b.until("24 80")  # until the browser says otherwise
        for sent, seen in (((132, 43), "43 132"), ((1, 99999), "500 2")):
            b.resize(*sent)
            b.type("stty size\n")
            await b.until(seen)
        for ignored in (b"nonsense", b"[1]", b'{"type":"other"}', b'{"type":"resize","cols":"9","rows":9}'):
            b.send(ws.TEXT, ignored)
        b.type("stty size\n")
        await b.until("500 2")
        await b.leave()
    run(scenario)


@pytest.mark.parametrize("text, size", [
    (b'{"type":"resize","cols":80,"rows":24}', (80, 24)),
    (b'{"type":"resize","cols":-5,"rows":501}', (2, 500)),
    (b'{"type":"resize","cols":true,"rows":24}', None),
    (b'{"type":"resize","cols":80.5,"rows":24}', None),
    (b'{"type":"resize","cols":80}', None),
    (b"[" * 200_000, None),
])
def test_parse_resize(text, size):
    assert term.parse_resize(text) == size


def test_two_clients_are_independent(run):
    async def scenario(path):
        one, two = await Browser.open(path), await Browser.open(path)
        for b, name in ((one, "one"), (two, "two")):
            b.type(f"stty -echo; me={name}; echo \"[$me]\"\n")
            await b.until(f"[{name}]")
        await one.leave()  # the second child must not hold the first one's pty, nor end with it
        two.type("echo \"still $me\"\n")
        await two.until("still two")
        await two.leave()
    run(scenario)


def test_ping_and_close_from_the_browser(run):
    async def scenario(path):
        b = await Browser.open(path)
        b.send(ws.PING, b"hi")
        while (got := await b.frame())[0] != ws.PONG:
            pass
        assert got[1] == b"hi"
        b.send(ws.CLOSE, struct.pack("!H", 1001))
        assert await b.closed() == (1001, "")
        await b.leave()
    run(scenario)


def test_the_end_of_the_command_closes_with_a_reason(run):
    async def scenario(path):
        b = await Browser.open(path)
        assert await b.closed() == (1000, "the terminal ended")
        await b.leave()
    run(scenario, quick(("true",)))


def test_a_command_that_cannot_start_says_so(run):
    async def scenario(path):
        b = await Browser.open(path)
        await b.until("cannot start /no/such/command")
        assert (await b.closed())[0] == 1000
        await b.leave()
    run(scenario, quick(("/no/such/command",)))


def test_protocol_errors_close_with_their_code(run):
    async def scenario(path):
        for bad, code in ((ws.binary(b"unmasked"), 1002), (b"\x82\xff" + bytes(5) + b"\x20\0\0" + b"mask", 1009)):
            b = await Browser.open(path)
            b.writer.write(bad)
            assert (await b.closed())[0] == code
            await b.leave()
    run(scenario)


def test_a_bad_request_is_refused(run):
    async def scenario(path):
        b = await Browser.open(path, "GET / HTTP/1.1\r\nHost: kai\r\n\r\n")
        assert b.status == b"426"
        await b.leave()
        reader, writer = await asyncio.open_unix_connection(path)  # says nothing
        assert await reader.read() == b""
        writer.close()
    run(scenario, quick(request_timeout=0.2))


def test_waits_for_the_session(run, tmp_path):
    flag = tmp_path / "flag"

    async def scenario(path):
        b = await Browser.open(path)
        b.resize(100, 30)
        b.type("stty size\n")  # kept until the session is there
        await asyncio.sleep(0.4)
        flag.touch()
        await b.until("30 100")
        await b.leave()
    run(scenario, term.Server(SH, ("test", "-e", str(flag))))


def test_a_missing_session_closes_with_a_reason(run):
    async def scenario(path):
        b = await Browser.open(path)
        assert await b.closed() == (1013, "the kAI session is not running")
        await b.leave()
    run(scenario, term.Server(SH, ("false",), ready_timeout=0.3))
    run(scenario, term.Server(SH, ("sleep", "60"), ready_timeout=0.3))  # a tmux that hangs


def test_at_most_max_connections(run):
    async def scenario(path):
        browsers = [await Browser.open(path) for _ in range(8)]
        assert [b.status for b in browsers] == [b"101"] * 8
        extra = await Browser.open(path)
        assert extra.status == b"503"
        for b in (*browsers, extra):
            await b.leave()
    run(scenario)


def test_a_slow_browser_stops_the_terminal_and_loses_nothing(run, tmp_path):
    count = tmp_path / "count"
    # writes 4 MB, noting its progress after each 64 KB
    script = f"stty raw; for i in $(seq 64); do head -c 65536 /dev/zero; echo $i > {count}; done; sleep 60"

    async def scenario(path):
        b = Browser(*await asyncio.open_unix_connection(path, limit=1024))
        b.writer.write(REQUEST.encode())
        await b.reader.readuntil(b"\r\n\r\n")
        seen = None
        while (now := count.read_text() if count.exists() else "") != seen or not now:
            seen = now
            await asyncio.sleep(0.5)
        assert int(seen) < 32  # stuck well before the end
        got = 0
        while got < 64 * 65536:
            opcode, data = await b.frame()
            got += len(data) if opcode == ws.BINARY else 0
        assert got == 64 * 65536
        await b.leave()
    run(scenario, quick(("sh", "-c", script)))


def test_a_large_paste_arrives_whole(run):
    async def scenario(path):
        b = await Browser.open(path)
        await b.until("go")
        b.send(ws.BINARY, b"x" * 1_000_000)
        await b.until("1000000")
        await b.leave()
    run(scenario, quick(("sh", "-c", "stty raw -echo; echo go; sleep 0.3; head -c 1000000 | wc -c; sleep 60")))


def test_dead_peers_are_dropped_and_answering_ones_kept(run):
    async def scenario(path):
        dead, alive = await Browser.open(path), await Browser.open(path)
        for _ in range(3):
            while (await alive.frame())[0] != ws.PING:
                pass
            alive.send(ws.PONG)
        with pytest.raises((asyncio.IncompleteReadError, ConnectionError)):
            while True:
                assert (await dead.frame())[0] != ws.CLOSE
        alive.type("echo o''k\n")
        await alive.until("ok")
        await dead.leave()
        await alive.leave()
    run(scenario, quick(ping_every=1))  # a busy machine must not look like a dead browser


def test_a_command_that_ignores_the_hangup_is_killed(run):
    async def scenario(path):
        b = await Browser.open(path)
        await b.until("ready")
        await b.leave()
    run(scenario, quick(("sh", "-c", "trap '' HUP; echo ready; while :; do sleep 0.1; done")))


def test_errors_are_logged_without_content(run, capsys, monkeypatch):
    def broken(fd, size):
        raise RuntimeError("secret content")

    async def scenario(path):
        b = await Browser.open(path)
        b.type("echo o''k\n")
        await b.until("ok")
        monkeypatch.setattr(term, "set_size", broken)
        b.resize(90, 30)
        assert await b.reader.read() is not None
        await b.leave()
    run(scenario)
    err = capsys.readouterr().err
    assert "RuntimeError at test_kai_term.py" in err and "secret" not in err


def test_the_socket_is_private_and_replaces_a_stale_one(run, tmp_path):
    path = tmp_path / "term.sock"
    with socket.socket(socket.AF_UNIX) as stale:
        stale.bind(str(path))
    old_umask = os.umask(0)
    try:
        async def scenario(_):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            b = await Browser.open(str(path))
            await b.leave()
        run(scenario)
        assert os.umask(0) == 0  # restored
    finally:
        os.umask(old_umask)


def test_another_file_at_the_path_is_an_error(tmp_path, capsys):
    path = tmp_path / "term.sock"
    path.write_text("mine")
    assert term.main(["--socket", str(path), "sh"]) == 1
    assert "cannot listen on" in capsys.readouterr().err
    assert path.read_text() == "mine"
