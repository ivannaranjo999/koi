"""The server side of WebSocket (RFC 6455) as pure functions and a parser. No I/O and no extensions.

`accept()` answers the HTTP upgrade request; `Frames` turns received bytes into messages; `binary`, `ping`,
`pong` and `close` build frames to send. `term.py` does the reading and writing.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
from collections.abc import Iterator
from dataclasses import dataclass

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 1024 * 1024

CONTINUATION, TEXT, BINARY, CLOSE, PING, PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA

# close codes
NORMAL, PROTOCOL_ERROR, BAD_DATA, TOO_BIG, TRY_LATER = 1000, 1002, 1007, 1009, 1013
NO_CODE = 1005  # reported for a close frame without a code, never sent


class HandshakeError(Exception):
    """The request is not a WebSocket upgrade. `status` is the HTTP status line to answer with."""

    def __init__(self, status: str):
        super().__init__(status)
        self.status = status


class ProtocolError(Exception):
    """The client broke the protocol: close the connection with `code` and `reason`."""

    def __init__(self, code: int, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


@dataclass(frozen=True)
class Message:
    """One whole message (fragments joined). `code` is set for a close."""
    kind: int  # TEXT, BINARY, CLOSE, PING or PONG
    data: bytes = b""
    code: int = 0


# -------------------------------------------------------------- handshake
def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode("latin-1")).digest()).decode()


def accept(request: bytes) -> bytes:
    """The `101` response for an upgrade request (everything up to the empty line)."""
    first, *lines = request.decode("latin-1").split("\r\n")
    headers: dict[str, str] = {}
    for line in lines:
        name, colon, value = line.partition(":")
        if colon:
            name = name.strip().lower()
            headers[name] = f"{headers[name]},{value.strip()}" if name in headers else value.strip()

    def has(name: str, token: str) -> bool:
        return token in [t.strip().lower() for t in headers.get(name, "").split(",")]

    parts = first.split(" ")
    if len(parts) != 3 or parts[0] != "GET" or parts[2] != "HTTP/1.1":
        raise HandshakeError("400 Bad Request")
    if not has("upgrade", "websocket") or not has("connection", "upgrade") \
            or headers.get("sec-websocket-version") != "13":
        raise HandshakeError("426 Upgrade Required")
    key = headers.get("sec-websocket-key", "")
    try:
        valid = len(base64.b64decode(key, validate=True)) == 16
    except (binascii.Error, ValueError):
        valid = False
    if not valid:
        raise HandshakeError("400 Bad Request")
    return ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n").encode()


def refuse(status: str) -> bytes:
    """An HTTP response for a request that does not become a WebSocket."""
    extra = "Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\n" if status.startswith("426") else ""
    return f"HTTP/1.1 {status}\r\n{extra}Content-Length: 0\r\nConnection: close\r\n\r\n".encode()


# ----------------------------------------------------------------- writer
def frame(opcode: int, payload: bytes = b"") -> bytes:
    """One unfragmented, unmasked frame, as a server sends it."""
    size = len(payload)
    if size < 126:
        head = bytes([0x80 | opcode, size])
    elif size < 1 << 16:
        head = bytes([0x80 | opcode, 126]) + size.to_bytes(2, "big")
    else:
        head = bytes([0x80 | opcode, 127]) + size.to_bytes(8, "big")
    return head + payload


def binary(payload: bytes) -> bytes:
    return frame(BINARY, payload)


def ping() -> bytes:
    return frame(PING)


def pong(payload: bytes) -> bytes:
    return frame(PONG, payload)


def close(code: int, reason: str = "") -> bytes:
    if code == NO_CODE:
        return frame(CLOSE)
    text = reason.encode()[:123].decode(errors="ignore")  # a control frame holds 125 bytes
    return frame(CLOSE, code.to_bytes(2, "big") + text.encode())


# ----------------------------------------------------------------- reader
def unmask(payload: bytes, mask: bytes) -> bytes:
    size = len(payload)
    key = (mask * (size // 4 + 1))[:size]
    return (int.from_bytes(payload, "big") ^ int.from_bytes(key, "big")).to_bytes(size, "big")


def _closing(payload: bytes) -> Message:
    if not payload:
        return Message(CLOSE, code=NO_CODE)
    code = int.from_bytes(payload[:2], "big")
    if len(payload) < 2 or not (1000 <= code <= 1014 and code not in (1004, 1005, 1006) or 3000 <= code <= 4999):
        raise ProtocolError(PROTOCOL_ERROR, "bad close code")
    _check_text(payload[2:])
    return Message(CLOSE, payload[2:], code)


def _check_text(data: bytes) -> None:
    try:
        data.decode()
    except UnicodeDecodeError:
        raise ProtocolError(BAD_DATA, "text is not UTF-8") from None


class Frames:
    """Client frames in, whole messages out: `feed()` bytes as they come, then go through `messages()`.

    Holds at most one message of `limit` bytes plus what was fed last.
    """

    def __init__(self, limit: int = MAX_MESSAGE):
        self.limit = limit
        self._buffer = bytearray()
        self._kind = 0  # of the fragmented message being received, 0 = none
        self._parts = bytearray()

    def feed(self, data: bytes) -> None:
        self._buffer += data

    def messages(self) -> Iterator[Message]:
        """Every complete message. Raises ProtocolError after the good messages before the error."""
        while (found := self._next_frame()) is not None:
            message = self._message(*found)
            if message is not None:
                yield message

    def _next_frame(self) -> tuple[bool, int, bytes] | None:
        """(final, opcode, payload), or None until the rest of the frame arrives."""
        buf = self._buffer
        if len(buf) < 2:
            return None
        final, opcode, size = bool(buf[0] & 0x80), buf[0] & 0x0F, buf[1] & 0x7F
        if buf[0] & 0x70:
            raise ProtocolError(PROTOCOL_ERROR, "reserved bits are set")
        if not buf[1] & 0x80:
            raise ProtocolError(PROTOCOL_ERROR, "client frames must be masked")
        if opcode not in (CONTINUATION, TEXT, BINARY, CLOSE, PING, PONG):
            raise ProtocolError(PROTOCOL_ERROR, "unknown opcode")
        if opcode >= CLOSE and (not final or size > 125):
            raise ProtocolError(PROTOCOL_ERROR, "bad control frame")
        start = 2
        if size >= 126:
            start += 2 if size == 126 else 8
            if len(buf) < start:
                return None
            size = int.from_bytes(buf[2:start], "big")
        if opcode < CLOSE and size + len(self._parts) > self.limit:
            raise ProtocolError(TOO_BIG, f"a message is limited to {self.limit} bytes")
        end = start + 4 + size
        if len(buf) < end:
            return None
        payload = unmask(bytes(buf[start + 4:end]), bytes(buf[start:start + 4]))
        del buf[:end]
        return final, opcode, payload

    def _message(self, final: bool, opcode: int, payload: bytes) -> Message | None:
        """The message this frame completes, if any."""
        if opcode == CLOSE:
            return _closing(payload)
        if opcode >= CLOSE:
            return Message(opcode, payload)
        if (opcode == CONTINUATION) != bool(self._kind):
            raise ProtocolError(PROTOCOL_ERROR, "fragment out of order")
        self._kind = self._kind or opcode
        self._parts += payload
        if not final:
            return None
        message = Message(self._kind, bytes(self._parts))
        self._kind = 0
        self._parts.clear()
        if message.kind == TEXT:
            _check_text(message.data)
        return message
