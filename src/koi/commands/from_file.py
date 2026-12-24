"""The text of a `--from FILE` option (`-` = standard input): `koi workflow set`, `koi role set`."""
from __future__ import annotations

import sys
from pathlib import Path


def read_text(source: str) -> str:
    """The whole text; a file that cannot be read ends the command (exit 1) with one line."""
    try:
        return sys.stdin.read() if source == "-" else Path(source).expanduser().read_text(encoding="utf-8")
    except OSError as e:
        raise SystemExit(f"koi: cannot read {source}: {e.strerror or e}")
    except UnicodeDecodeError:
        raise SystemExit(f"koi: cannot read {source}: it is not UTF-8 text")
