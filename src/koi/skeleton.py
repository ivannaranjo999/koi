"""The outline of a JavaScript source: its top-level declarations, for `archtwins`.

Pure functions, stdlib only, no AI and no network.
"""
from __future__ import annotations

import re

_JS_PATTERNS = [
    re.compile(r"^(export\s+(?:default\s+)?)?(?:async\s+)?function\b[^{\n]*"),
    re.compile(r"^(export\s+(?:default\s+)?)?(?:abstract\s+)?class\b[^{\n]*"),
    re.compile(r"^export\b[^{\n=]*(?:=[^\n{]*)?"),
    re.compile(r"^(?:const|let|var)\s+\w+\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>"),
]


def outline_js(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        if not line or line[0] in " \t/*":
            continue
        for pat in _JS_PATTERNS:
            m = pat.match(line)
            if m:
                out.append(line[: m.end()].rstrip().rstrip("{").rstrip())
                break
    return out
