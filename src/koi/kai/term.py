"""kAI's terminal server: a WebSocket on a unix socket, attached to the tmux session `kai`.

`python3 -m koi.kai.term [--socket PATH] [COMMAND ...]`, started by `session.sh` inside koi-kai. The dashboard
container reaches it through the shared volume. The protocol is described in docs/kai.md ("Terminal server").

One process, one thread (so forking is safe), one `tmux attach` in its own pty per connection. Nothing here
decodes or logs what the terminal shows.
"""
from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import os
import pty
import signal
import struct
import subprocess
import sys
import termios
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field

from koi.kai import RUN_DIR, ws

SOCKET = f"{RUN_DIR}/term.sock"
ATTACH = ("tmux", "attach", "-t", "=kai")
READY = ("tmux", "has-session", "-t", "=kai")
CHUNK = 64 * 1024
SIZE_RANGE = (2, 500)

Closing = tuple[int, str] | None  # (code, reason) to send; None = the browser is gone


def parse_resize(text: bytes) -> tuple[int, int] | None:
    """(cols, rows) of a resize message, kept within SIZE_RANGE. None for anything else."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("type") != "resize":
        return None
    size = data.get("cols"), data.get("rows")
    if any(type(n) is not int for n in size):
        return None
    low, high = SIZE_RANGE
    return max(low, min(high, size[0])), max(low, min(high, size[1]))


def set_size(fd: int, size: tuple[int, int]) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", size[1], size[0], 0, 0))


def spawn(command: tuple[str, ...], size: tuple[int, int]) -> tuple[int, int]:
    """Run `command` in a new pty: (pid, the pty's fd)."""
    pid, fd = pty.fork()
    if pid == 0:
        try:
            set_size(0, size)
            signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # Python ignores it, and that is inherited
            os.execvpe(command[0], command, {**os.environ, "TERM": "xterm-256color"})
        except OSError as e:
            os.write(2, f"cannot start {command[0]}: {e.strerror}\r\n".encode())
        finally:
            os._exit(127)
    os.set_inheritable(fd, False)  # or the next connection's child keeps this pty open
    os.set_blocking(fd, False)
    return pid, fd


async def end_child(pid: int, grace: float = 2) -> None:
    """Hang up and reap the child; kill it when it does not end."""
    for sig, wait in ((signal.SIGHUP, grace), (signal.SIGKILL, None)):
        os.kill(pid, sig)  # not reaped yet, so the pid is still ours
        deadline = time.monotonic() + wait if wait is not None else None
        while deadline is None or time.monotonic() < deadline:
            if os.waitpid(pid, os.WNOHANG)[0]:
                return
            await asyncio.sleep(0.02)


async def _wait_fd(add: Callable, remove: Callable, fd: int) -> None:
    """Until `fd` can be read or written (`add`/`remove` are the loop's reader or writer functions)."""
    ready = asyncio.Event()
    add(fd, ready.set)
    try:
        await ready.wait()
    finally:
        remove(fd)


@dataclass
class Server:
    command: tuple[str, ...] = ATTACH
    ready: tuple[str, ...] | None = READY  # must succeed before `command` starts
    ready_timeout: float = 10
    ping_every: float = 30
    request_timeout: float = 10
    close_timeout: float = 5
    max_connections: int = 8
    open: set = field(default_factory=set)

    async def listen(self, path: str) -> asyncio.Server:
        """Listen on `path`, readable by this user only. A socket file left by a crash is replaced."""
        umask = os.umask(0o177)  # the socket never exists with a wider mode
        try:
            return await asyncio.start_unix_server(self._connected, path, limit=CHUNK)
        finally:
            os.umask(umask)

    async def _connected(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        me = asyncio.current_task()
        try:
            if await self._handshake(reader, writer):
                self.open.add(me)
                await Connection(self, reader, writer).run()
        except (ConnectionError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
            pass  # gone, or never sent a proper request
        except Exception as e:
            # where, not what: a message could quote terminal content
            at = traceback.extract_tb(e.__traceback__)[-1]
            print(f"koi-kai terminal: {type(e).__name__} at {os.path.basename(at.filename)}:{at.lineno}",
                  file=sys.stderr, flush=True)
        finally:
            await self._hang_up(writer)
            self.open.discard(me)

    async def _handshake(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bool:
        request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), self.request_timeout)
        try:
            answer = ws.accept(request)
        except ws.HandshakeError as e:
            writer.write(ws.refuse(e.status))
            return False
        if len(self.open) >= self.max_connections:
            writer.write(ws.refuse("503 Service Unavailable"))
            return False
        writer.write(answer)
        return True

    async def _hang_up(self, writer: asyncio.StreamWriter) -> None:
        """Close after sending what is left, but do not wait forever for a browser that does not read."""
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), self.close_timeout)
        except OSError:  # a TimeoutError too
            writer.transport.abort()


class Connection:
    """One browser terminal: its WebSocket, and its own `tmux attach` in a pty."""

    def __init__(self, server: Server, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.server = server
        self.reader = reader
        self.writer = writer
        self.size = (80, 24)
        self.pid = 0
        self.fd = -1
        self.started = asyncio.Event()
        self.heard = True  # anything received since the last ping

    async def run(self) -> None:
        """Until one side ends. Leaves no child, no fd and no task behind."""
        self.writer.transport.set_write_buffer_limits(high=CHUNK)
        tasks = [asyncio.create_task(part) for part in (self._output(), self._input(), self._keep_alive())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            closing = next(t for t in tasks if t in done).result()
            if closing:
                self.writer.write(ws.close(*closing))
        except ws.ProtocolError as e:
            self.writer.write(ws.close(e.code, e.reason))
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self.pid:
                os.close(self.fd)
                await end_child(self.pid)

    async def _send(self, data: bytes) -> None:
        """Send, then wait while the browser is slow. This wait is what stops reading the pty."""
        self.writer.write(data)
        await self.writer.drain()

    # ------------------------------------------------- terminal to browser
    async def _output(self) -> Closing:
        try:
            await asyncio.wait_for(self._session_ready(), self.server.ready_timeout)
        except TimeoutError:
            return ws.TRY_LATER, "the kAI session is not running"
        self.pid, self.fd = spawn(self.server.command, self.size)
        self.started.set()
        loop = asyncio.get_running_loop()
        while True:
            await _wait_fd(loop.add_reader, loop.remove_reader, self.fd)
            try:
                data = os.read(self.fd, CHUNK)
            except BlockingIOError:
                continue
            except OSError:  # EIO: the command ended
                data = b""
            if not data:
                return ws.NORMAL, "the terminal ended"
            await self._send(ws.binary(data))

    async def _session_ready(self) -> None:
        while self.server.ready:
            check = subprocess.Popen(self.server.ready, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
            try:
                while check.poll() is None:
                    await asyncio.sleep(0.02)
            finally:
                if check.poll() is None:
                    check.kill()
                    check.wait()
            if check.returncode == 0:
                return
            await asyncio.sleep(0.25)

    # ------------------------------------------------- browser to terminal
    async def _input(self) -> Closing:
        frames = ws.Frames()
        while data := await self.reader.read(CHUNK):
            self.heard = True
            frames.feed(data)
            for message in frames.messages():
                if message.kind == ws.CLOSE:
                    return message.code, ""
                await self._handle(message)
        return None

    async def _handle(self, message: ws.Message) -> None:
        if message.kind == ws.PING:
            await self._send(ws.pong(message.data))
        elif message.kind == ws.BINARY:
            await self._type(message.data)
        elif message.kind == ws.TEXT and (size := parse_resize(message.data)):
            self.size = size
            if self.pid:
                set_size(self.fd, size)

    async def _type(self, keys: bytes) -> None:
        await self.started.wait()
        loop = asyncio.get_running_loop()
        left = memoryview(keys)
        while left:
            try:
                left = left[os.write(self.fd, left):]
            except BlockingIOError:
                await _wait_fd(loop.add_writer, loop.remove_writer, self.fd)
            except OSError:  # the command ended; _output reports it
                return

    async def _keep_alive(self) -> Closing:
        """Ping regularly; end the connection when nothing came back since the last ping."""
        while self.heard:
            self.heard = False
            self.writer.write(ws.ping())  # no drain: a stuck browser must not stop this check
            await asyncio.sleep(self.server.ping_every)
        self.writer.transport.abort()
        return None


async def serve(server: Server, path: str) -> None:
    async with await server.listen(path) as sockets:
        await sockets.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m koi.kai.term", description="kAI's terminal server.")
    parser.add_argument("--socket", default=os.environ.get("KOI_KAI_SOCKET") or SOCKET,
                        help="unix socket to listen on (default: $KOI_KAI_SOCKET or %(default)s)")
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="run this in each terminal instead of attaching to the tmux session (tests)")
    args = parser.parse_args(argv)
    server = Server(command=tuple(args.command), ready=None) if args.command else Server()
    try:
        asyncio.run(serve(server, args.socket))
    except OSError as e:
        print(f"koi-kai terminal: cannot listen on {args.socket}: {e.strerror or e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
