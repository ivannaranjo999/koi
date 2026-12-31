"""Read and change a text file of a repository without touching what is not changed: old code has other encodings
than UTF-8 and other line endings than LF, and koi must hand every such byte back."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")


def lines(text: str) -> list[str]:
    """The lines of a text with their endings, split where the bytes of the file have a line ending. `str.splitlines`
    also ends a line at a form feed and at byte 0x85, the `…` of Windows-1252: never use it on text that is written back."""
    return _LINE.findall(text)


def codec_of(*blobs: bytes) -> str | None:
    """The codec that reads all versions of one file and writes them back byte for byte: `utf-8`, or `latin-1` for any
    8-bit encoding (each byte is one character). None when they do not share one, or for binary data."""
    if any(b"\0" in b for b in blobs):
        return None
    valid = [_is_utf8(b) for b in blobs]
    if all(valid):
        return "utf-8"
    return None if any(ok and not b.isascii() for ok, b in zip(valid, blobs)) else "latin-1"


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def decode(data: bytes) -> str:
    """The text with LF line endings, as `Path.read_text` gives it for a UTF-8 file."""
    return data.decode("utf-8" if _is_utf8(data) else "latin-1").replace("\r\n", "\n").replace("\r", "\n")


def read(path: Path) -> str:
    return decode(path.read_bytes())


def main_ending(data: bytes) -> bytes:
    """The line ending most lines have; LF for a file without one."""
    ends = Counter(line[len(line.rstrip(b"\r\n")):] for line in data.splitlines(keepends=True))
    del ends[b""]
    return max(ends, key=ends.__getitem__) if ends else b"\n"


def write_like(path: Path, text: str) -> None:
    """Write `text` (LF line endings, from `read` and then changed) in the encoding and with the line endings the file
    has. The lines before the first and after the last change keep their exact bytes. A character the encoding does not
    have becomes `?`."""
    old = path.read_bytes()
    data = text.encode("utf-8") if _is_utf8(old) else text.encode("latin-1", errors="replace")
    before, after, end = old.splitlines(keepends=True), data.splitlines(keepends=True), main_ending(old)
    plain = [line.rstrip(b"\r\n") + b"\n" if line.endswith((b"\n", b"\r")) else line for line in before]
    head, tail, most = 0, 0, min(len(plain), len(after))
    while head < most and plain[head] == after[head]:
        head += 1
    while tail < most - head and plain[-1 - tail] == after[-1 - tail]:
        tail += 1
    middle = [line[:-1] + end if line.endswith(b"\n") else line for line in after[head:len(after) - tail]]
    path.write_bytes(b"".join(before[:head] + middle + before[len(before) - tail:]))
