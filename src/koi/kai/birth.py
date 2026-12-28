"""When a file was created: tells a new file from the old one when the disk gives it the same inode number.

ext4 does that at once. Writing to a file does not change its creation time (it does change `st_ctime`). Python
has no `os.statx` before 3.15, so this calls the C library.
"""
from __future__ import annotations

import ctypes
import os
import struct
from pathlib import Path

AT_FDCWD = -100
STATX_BTIME = 0x800
STRUCT_SIZE = 256
BTIME_AT = 80  # offset of stx_btime in struct statx: seconds (s64), nanoseconds (u32)


def born_ns(path: Path) -> int | None:
    """Creation time of `path` (links are followed) in nanoseconds; None when the system or its disk has none."""
    try:
        return int(os.stat(path).st_birthtime * 1e9)  # macOS
    except AttributeError:
        pass
    except OSError:
        return None
    try:
        statx = ctypes.CDLL(None).statx
    except (AttributeError, OSError, TypeError):  # an old C library, or another system
        return None
    out = ctypes.create_string_buffer(STRUCT_SIZE)
    if statx(AT_FDCWD, os.fsencode(path), 0, STATX_BTIME, out) != 0:
        return None
    if not struct.unpack_from("=I", out)[0] & STATX_BTIME:
        return None
    seconds, nanoseconds = struct.unpack_from("=qI", out, BTIME_AT)
    return seconds * 1_000_000_000 + nanoseconds
