"""WebSocket frames and handshake, server side (T-453)."""

import pytest

from koi.kai import ws

MASK = b"\x37\xfa\x21\x3d"


def client(opcode, payload=b"", final=True, mask=MASK):
    """A client frame, with the shortest length form."""
    size = len(payload)
    if size < 126:
        length = bytes([0x80 | size])
    elif size < 1 << 16:
        length = b"\xfe" + size.to_bytes(2, "big")
    else:
        length = b"\xff" + size.to_bytes(8, "big")
    body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes([(0x80 if final else 0) | opcode]) + length + mask + body


def parse(data, **kw):
    frames = ws.Frames(**kw)
    frames.feed(data)
    return list(frames.messages())


def error(data, **kw):
    with pytest.raises(ws.ProtocolError) as e:
        parse(data, **kw)
    return e.value.code


# -------------------------------------------------------------- handshake
REQUEST = ("GET /term HTTP/1.1\r\nHost: kai\r\nUpgrade: WebSocket\r\nConnection: keep-alive, Upgrade\r\n"
           "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")


def test_the_rfc_example_key():
    assert ws.accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    answer = ws.accept(REQUEST.encode())
    assert answer.startswith(b"HTTP/1.1 101 ") and answer.endswith(b"\r\n\r\n")
    assert b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n" in answer


@pytest.mark.parametrize("old, new, status", [
    ("GET", "POST", "400"),
    ("HTTP/1.1", "HTTP/1.0", "400"),
    ("Upgrade: WebSocket", "Upgrade: h2c", "426"),
    ("keep-alive, Upgrade", "keep-alive", "426"),
    ("Version: 13", "Version: 8", "426"),
    ("dGhlIHNhbXBsZSBub25jZQ==", "c2hvcnQ=", "400"),
    ("dGhlIHNhbXBsZSBub25jZQ==", "\xe9", "400"),
    ("Sec-WebSocket-Key", "X-Key", "400"),
])
def test_other_requests_are_refused(old, new, status):
    with pytest.raises(ws.HandshakeError) as e:
        ws.accept(REQUEST.replace(old, new).encode("latin-1"))
    assert e.value.status.startswith(status)
    assert ws.refuse(e.value.status).startswith(f"HTTP/1.1 {status} ".encode())


# ----------------------------------------------------------------- frames
def test_the_rfc_example_frames():
    assert parse(bytes.fromhex("818537fa213d7f9f4d5158")) == [ws.Message(ws.TEXT, b"Hello")]
    assert ws.frame(ws.TEXT, b"Hello") == bytes.fromhex("810548656c6c6f")


@pytest.mark.parametrize("size, head", [
    (0, "8200"), (125, "827d"), (126, "827e007e"), (65535, "827effff"), (65536, "827f0000000000010000"),
])
def test_length_forms(size, head):
    data = bytes(i % 251 for i in range(size))
    assert ws.binary(data) == bytes.fromhex(head) + data
    assert parse(client(ws.BINARY, data)) == [ws.Message(ws.BINARY, data)]


def test_bytes_may_arrive_one_at_a_time():
    frames, seen = ws.Frames(), []
    for byte in client(ws.BINARY, b"x" * 200) + client(ws.PING, b"p") + client(ws.TEXT, "é😀".encode()):
        frames.feed(bytes([byte]))
        seen += frames.messages()
    assert seen == [ws.Message(ws.BINARY, b"x" * 200), ws.Message(ws.PING, b"p"),
                    ws.Message(ws.TEXT, "é😀".encode())]


def test_fragments_with_a_ping_between_them():
    emoji = "😀".encode()  # split inside the character
    data = (client(ws.TEXT, emoji[:2], final=False) + client(ws.PING, b"?")
            + client(ws.CONTINUATION, b"", final=False) + client(ws.CONTINUATION, emoji[2:])
            + client(ws.BINARY, b"next"))
    assert parse(data) == [ws.Message(ws.PING, b"?"), ws.Message(ws.TEXT, emoji), ws.Message(ws.BINARY, b"next")]


@pytest.mark.parametrize("payload, code, reason", [
    (b"", ws.NO_CODE, b""), (b"\x03\xe8", 1000, b""), (b"\x03\xe9bye", 1001, b"bye"), (b"\x0f\xa0", 4000, b""),
])
def test_close(payload, code, reason):
    assert parse(client(ws.CLOSE, payload)) == [ws.Message(ws.CLOSE, reason, code)]
    assert ws.close(code, reason.decode()) == ws.frame(ws.CLOSE, payload)


def test_a_long_close_reason_is_cut_between_characters():
    sent = ws.close(1000, "é" * 100)
    assert len(sent) <= 127
    sent[4:].decode()


@pytest.mark.parametrize("data", [
    ws.binary(b"unmasked"),
    b"\xc2" + client(ws.BINARY, b"x")[1:],  # reserved bit
    client(0x3), client(0xB),
    client(ws.PING, b"x", final=False),
    client(ws.PING, b"x" * 126),
    client(ws.CONTINUATION, b"x"),
    client(ws.TEXT, b"a", final=False) + client(ws.TEXT, b"b"),
    client(ws.CLOSE, b"\x03"), client(ws.CLOSE, b"\x03\xed"), client(ws.CLOSE, b"\x00\x01"),
])
def test_protocol_errors(data):
    assert error(data) == ws.PROTOCOL_ERROR


def test_text_must_be_utf8():
    assert error(client(ws.TEXT, b"\xff")) == ws.BAD_DATA
    assert error(client(ws.CLOSE, b"\x03\xe8\xff")) == ws.BAD_DATA


def test_oversized_messages():
    assert parse(client(ws.BINARY, bytes(ws.MAX_MESSAGE)))[0].data == bytes(ws.MAX_MESSAGE)
    # refused by the announced length, before the data arrives
    assert error(client(ws.BINARY, bytes(ws.MAX_MESSAGE + 1))[:10]) == ws.TOO_BIG
    assert error(b"\x82\xff" + b"\xff" * 8) == ws.TOO_BIG
    assert error(client(ws.BINARY, b"abc", final=False) + client(ws.CONTINUATION, b"def"), limit=5) == ws.TOO_BIG
    # a control frame between large fragments does not count
    assert len(parse(client(ws.BINARY, b"abcde", final=False) + client(ws.PING, b"p"), limit=5)) == 1


def test_messages_before_an_error_are_delivered():
    frames = ws.Frames()
    frames.feed(client(ws.BINARY, b"ok") + ws.binary(b"unmasked"))
    messages = frames.messages()
    assert next(messages).data == b"ok"
    with pytest.raises(ws.ProtocolError):
        next(messages)
