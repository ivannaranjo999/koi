"""Mappings written on one line (`{model: opus, max_parallel: 1}`): find the entries and take one out, on plain text.

Behind `yamledit.py`, which parses the whole file again after every edit, so a mistake here never reaches a file."""

from __future__ import annotations

import re

_KEY = re.compile(r"^(\s*)([A-Za-z0-9_][A-Za-z0-9_.\-]*|\"[^\"\\]*\"|'[^']*')\s*:(?=\s|$)")


def entries_of(text: str) -> list[tuple[str, int, int]] | None:
    """(key, start, end) of each entry of a one-line `{...}`; None when it is no simple one (it goes on in the next
    line, or has an entry without a plain key). start and end leave out the spaces around the entry."""
    if not (text.startswith("{") and text.endswith("}")):
        return None
    cuts, open_, quote, i = [0], [], "", 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote == "'" and text[i + 1] == "'":
                i += 1  # '' is one apostrophe
            elif c == quote:
                quote = ""
        elif c in "\"'" and text[i - 1] in " [,{:":
            quote = c
        elif c in "{[":
            open_.append(c)
        elif c in "}]":
            if not open_ or open_.pop() + c not in ("{}", "[]") or (not open_ and i < len(text) - 1):
                return None
        elif c == "," and len(open_) == 1:
            cuts.append(i)
        i += 1
    if open_ or quote:
        return None
    out = []
    for start, end in zip(cuts, [*cuts[1:], len(text) - 1]):
        entry = text[start + 1:end]
        if not entry.strip():
            continue  # `{}` or a comma after the last entry
        m = _KEY.match(entry)
        if not m:
            return None
        key = m[2][1:-1] if m[2][0] in "\"'" else m[2]
        out.append((key, start + 1 + len(m[1]), start + 1 + len(entry.rstrip())))
    return out


def without(text: str, path: list[str]) -> str | None:
    """The one-line mapping `text` without the key at `path`; "" (null) when it was the only one, None when that cannot
    be done."""
    entries = entries_of(text)
    at = [i for i, e in enumerate(entries or []) if e[0] == path[0]]
    if len(at) != 1:
        return None
    i = at[0]
    _, start, end = entries[i]
    if len(path) > 1:
        colon = start + _KEY.match(text[start:end]).end()
        value = text[colon:end].lstrip()
        inner = without(value, path[1:])
        return None if inner is None else text[:end - len(value)] + inner + text[end:]
    if len(entries) == 1:
        return ""
    if i + 1 < len(entries):
        return text[:start] + text[entries[i + 1][1]:]
    return text[:entries[i - 1][2]] + text[end:]
