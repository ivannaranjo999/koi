"""Edits of .env text: set or unset `KEY=value` lines, keeping comments and order. No file access."""

from __future__ import annotations

import re

_ENV_LINE = re.compile(r"^(\s*)(export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_ENV_PLAIN = re.compile(r"^[A-Za-z0-9_./:@+\-=,%~^]*$")


def env_quote(value: str) -> str:
    """The value as written after `KEY=`: plain when safe, else single- or double-quoted."""
    if "\n" in value or "\r" in value or "\0" in value:
        raise ValueError("secrets cannot contain line breaks")
    if value != value.strip() or value[:1] in "\"'" or value[-1:] in "\"'":
        raise ValueError("secrets cannot start or end with spaces or quotes")
    if _ENV_PLAIN.match(value):
        return value
    return f"'{value}'" if "'" not in value else f'"{value}"'


def env_set(text: str, key: str, value: str) -> str:
    """Set KEY=value: the first KEY line is rewritten (later duplicates dropped), else a line is appended."""
    from koi.config_secrets import parse_dotenv

    line_value = env_quote(value)
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    done = False
    for line in lines:
        m = _ENV_LINE.match(line)
        if m and m.group(3) == key:
            if done:
                continue
            out.append(f"{m.group(1)}{m.group(2) or ''}{key}={line_value}\n")
            done = True
        else:
            out.append(line)
    if not done:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append(f"{key}={line_value}\n")
    new = "".join(out)
    if parse_dotenv(new).get(key) != value:
        raise ValueError("the value could not be written so that koi reads it back unchanged")
    return new


def env_unset(text: str, key: str) -> str:
    """Empty every KEY line to a `KEY=` placeholder (ignored by koi); comments and order are kept."""
    from koi.config_secrets import parse_dotenv

    out = []
    for line in text.splitlines(keepends=True):
        m = _ENV_LINE.match(line)
        if m and m.group(3) == key:
            line = f"{m.group(1)}{m.group(2) or ''}{key}=\n"
        out.append(line)
    new = "".join(out)
    if key in parse_dotenv(new):
        raise ValueError(f"{key} could not be removed")
    return new
