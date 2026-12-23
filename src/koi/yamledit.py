"""Careful, comment-preserving edits of koi's config files (standard library + PyYAML only).

YAML: a line-based editor for block-mapping files such as `config.TEMPLATE`. It sets a scalar or an inline
list at a dotted path, inserts a missing key at the end of its section (creating the section if needed) and
deletes a key. Every untouched line stays byte-identical; a changed line keeps its trailing `# comment`.
Shapes it cannot edit safely (flow mappings, multi-line scalars, anchors, tags, several documents) raise
`UnsupportedYaml`. After every edit the result is parsed again and must equal the expected data, so a
file is never corrupted.

.env: set or unset `KEY=value` lines, keeping comments and order.

Files: `atomic_write` (temp file in the same directory + os.replace, optional mode) and `backup` (copy into
state/config-backups/<UTC timestamp>-<file>, the newest 20 per file kept; .env copies are mode 600).
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import yaml

from koi import paths

EDIT_HINT = "edit the file by hand with `koi config edit`"
KEEP_BACKUPS = 20


class UnsupportedYaml(ValueError):
    """The file uses a YAML shape this editor will not touch. Nothing was changed."""


_KEY = re.compile(r"^( *)([A-Za-z0-9_][A-Za-z0-9_.\-]*|\"[^\"\\]*\"|'[^']*')[ \t]*:(?:([ \t].*)|)$")
_GLOBAL_UNSAFE = re.compile(r"^(---|\.\.\.|%)|^\s*\?\s|^\s*<<\s*:")
_VALUE_UNSAFE = re.compile(r"^[&*!]")


class _Line:
    __slots__ = ("no", "indent", "key", "rest", "kind")

    def __init__(self, no: int, indent: int, key: str | None, rest: str, kind: str):
        self.no, self.indent, self.key, self.rest, self.kind = no, indent, key, rest, kind


def _scan(lines: list[str]) -> list[_Line]:
    """Content lines (not blank, not comment-only) with indent; `kind` is key, item (`- x`) or other."""
    out: list[_Line] = []
    for no, raw in enumerate(lines):
        text = raw.rstrip("\r\n")
        stripped = text.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" in text[: len(text) - len(text.lstrip())]:
            raise UnsupportedYaml(f"line {no + 1} is indented with a tab; {EDIT_HINT}")
        if _GLOBAL_UNSAFE.match(text):
            raise UnsupportedYaml(f"line {no + 1} uses YAML this editor does not handle; {EDIT_HINT}")
        indent = len(text) - len(text.lstrip(" "))
        m = _KEY.match(text)
        if m:
            key = m.group(2)
            if key[0] in "\"'":
                key = key[1:-1]
            out.append(_Line(no, indent, key, (m.group(3) or "").strip(), "key"))
        elif stripped.startswith("- ") or stripped == "-":
            out.append(_Line(no, indent, None, stripped, "item"))
        else:
            out.append(_Line(no, indent, None, stripped, "other"))
    return out


def split_comment(rest: str) -> tuple[str, str]:
    """('value', '# comment') of the text after `key:`; quotes and brackets are respected."""
    quote = None
    i = 0
    while i < len(rest):
        c = rest[i]
        if quote:
            if quote == '"' and c == "\\":
                i += 2
                continue
            if c == quote:
                if quote == "'" and rest[i + 1:i + 2] == "'":
                    i += 2
                    continue
                quote = None
        elif c in "\"'" and (i == 0 or rest[i - 1] in " [,{"):
            quote = c
        elif c == "#" and (i == 0 or rest[i - 1] in " \t"):
            return rest[:i].rstrip(), rest[i:]
        i += 1
    return rest.rstrip(), ""


def _block_end(content: list[_Line], idx: int) -> int:
    """Index (into `content`) one past the last content line that belongs to the value of content[idx]."""
    head = content[idx]
    j = idx + 1
    while j < len(content):
        ln = content[j]
        if ln.indent > head.indent or (ln.indent == head.indent and ln.kind == "item" and head.kind == "key"):
            j += 1
            continue
        break
    return j


def _children(content: list[_Line], start: int, end: int) -> list[int]:
    """Indexes of the direct child key lines in content[start:end] (the block of one mapping)."""
    if start >= end:
        return []
    indent = content[start].indent
    out = []
    for j in range(start, end):
        ln = content[j]
        if ln.indent < indent:
            raise UnsupportedYaml(f"line {ln.no + 1} is indented inconsistently; {EDIT_HINT}")
        if ln.indent == indent:
            if ln.kind != "key":
                raise UnsupportedYaml(f"line {ln.no + 1} is not a `key: value` line; {EDIT_HINT}")
            out.append(j)
    return out


def _indent_step(content: list[_Line]) -> int:
    steps = [ln.indent for ln in content if ln.indent > 0]
    return min(steps) if steps else 2


# ------------------------------------------------------------------ formatting
def _plain_ok(text: str, flow: bool) -> bool:
    if not text or text != text.strip() or "\n" in text or "#" in text or ": " in text or text.endswith(":"):
        return False
    if text[0] in "&*!|>%@`\"'{}[],?:":
        return False
    if flow and any(c in text for c in ",[]{}"):
        return False
    try:
        loaded = yaml.safe_load(f"[{text}]" if flow else f"k: {text}")
    except yaml.YAMLError:
        return False
    return (loaded == [text]) if flow else (loaded == {"k": text})


def format_scalar(value: Any, flow: bool = False) -> str:
    """YAML text for one value: plain when that reads back the same, else double-quoted."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ValueError("numbers must be finite")
        text = repr(value)
        if "e" in text and "." not in text.split("e")[0]:  # PyYAML needs 1.0e-05, not 1e-05
            mant, exp = text.split("e")
            text = f"{mant}.0e{exp}"
        return text
    if isinstance(value, str):
        return value if _plain_ok(value, flow) else json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        if flow:
            raise ValueError("nested lists are not supported")
        return "[" + ", ".join(format_scalar(v, flow=True) for v in value) + "]"
    if isinstance(value, dict) and flow:  # a mapping inside a list: `[a, {path: b, mode: ro}]`
        return "{" + ", ".join(f"{format_scalar(k, True)}: {format_scalar(v, True)}" for k, v in value.items()) + "}"
    raise ValueError(f"cannot write a {type(value).__name__} value")


def _with_value(raw_line: str, key_end: int, old_rest: str, new_value: str) -> str:
    """Rewrite one `key: value  # comment` line, keeping the comment at its column when possible."""
    nl = raw_line[len(raw_line.rstrip("\r\n")):]
    text = raw_line.rstrip("\r\n")
    head = text[:key_end]  # up to and including the colon
    _, comment = split_comment(old_rest)
    line = f"{head} {new_value}"
    if comment:
        col = text.find(comment, key_end)
        pad = max(1, col - len(line)) if col > 0 else 1
        line += " " * pad + comment
    return line + (nl or "\n")


# ------------------------------------------------------------------ data helpers
def _get_path(data: Any, path: list[str]) -> Any:
    for p in path:
        data = data[p]
    return data


def _expected_set(data: Any, path: list[str], value: Any) -> Any:
    data = copy.deepcopy(data) if data is not None else {}
    node = data
    for p in path[:-1]:
        if node.get(p) is None:
            node[p] = {}
        node = node[p]
    node[path[-1]] = value
    return data


def _expected_delete(data: Any, path: list[str]) -> Any:
    data = copy.deepcopy(data)
    parent = _get_path(data, path[:-1])
    del parent[path[-1]]
    if not parent and len(path) > 1:  # an emptied section stays as `section:` (null)
        _get_path(data, path[:-2])[path[-2]] = None
    return data


def _verify(new: str, expected: Any) -> str:
    try:
        got = yaml.safe_load(new)
    except yaml.YAMLError as e:
        raise UnsupportedYaml(f"the edit would not produce valid YAML ({e.__class__.__name__}); {EDIT_HINT}")
    if (got or {}) != (expected or {}):
        raise UnsupportedYaml(f"the file's layout cannot be edited safely; {EDIT_HINT}")
    return new


def _load(text: str) -> Any:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise UnsupportedYaml(f"the file is not valid YAML ({e}); {EDIT_HINT}")
    if data is not None and not isinstance(data, dict):
        raise UnsupportedYaml(f"the file is not a mapping of settings; {EDIT_HINT}")
    return data


def _locate(lines: list[str], content: list[_Line], path: list[str]):
    """Walk `path`. Returns (found index or None, depth reached, block (start, end) of the deepest mapping,
    indent of that mapping's parent key or -1)."""
    start, end, parent_indent = 0, len(content), -1
    for depth, part in enumerate(path):
        kids = _children(content, start, end)
        match = [j for j in kids if content[j].key == part]
        if len(match) > 1:
            raise UnsupportedYaml(f"`{part}` appears twice in the same section; {EDIT_HINT}")
        if not match:
            return None, depth, (start, end), parent_indent
        j = match[0]
        if depth == len(path) - 1:
            return j, depth, (start, end), parent_indent
        value, _ = split_comment(content[j].rest)
        if value:
            if value in ("null", "~"):
                raise UnsupportedYaml(f"`{'.'.join(path[:depth + 1])}` is set to null; {EDIT_HINT}")
            raise UnsupportedYaml(f"`{'.'.join(path[:depth + 1])}` is not a block section "
                                  f"(flow mapping or value on the same line); {EDIT_HINT}")
        start, end, parent_indent = j + 1, _block_end(content, j), content[j].indent
    raise AssertionError("unreachable")


def set_value(text: str, path: str | list[str], value: Any) -> str:
    """`text` with the value at dotted `path` set (key or sections inserted when missing)."""
    parts = path.split(".") if isinstance(path, str) else list(path)
    data = _load(text)
    expected = _expected_set(data, parts, value)
    lines = text.splitlines(keepends=True)
    content = _scan(lines)
    found, depth, (start, end), parent_indent = _locate(lines, content, parts)
    rendered = format_scalar(value)
    if found is not None:
        ln = content[found]
        old_value, _ = split_comment(ln.rest)
        stop = _block_end(content, found)
        if old_value and (_VALUE_UNSAFE.match(old_value) or old_value[0] in "|>{"):
            raise UnsupportedYaml(f"`{'.'.join(parts)}` has a value this editor does not change "
                                  f"(anchor, tag, block or flow mapping); {EDIT_HINT}")
        if stop > found + 1:
            kids = content[found + 1:stop]
            if old_value or not all(k.kind == "item" and not _VALUE_UNSAFE.match(k.rest[1:].strip()) for k in kids):
                raise UnsupportedYaml(f"`{'.'.join(parts)}` spans several lines; {EDIT_HINT}")
        raw = lines[ln.no]
        key_end = raw.index(":", ln.indent + len(ln.key)) + 1
        lines[ln.no] = _with_value(raw, key_end, ln.rest, rendered)
        if stop > found + 1:  # a block list (`- a` lines) becomes an inline list
            drop = {k.no for k in content[found + 1:stop]}
            lines = [line for i, line in enumerate(lines) if i not in drop]
        return _verify("".join(lines), expected)
    # insert the missing part of the path at the end of the deepest existing section
    step = _indent_step(content)
    if depth == 0:  # a new top-level section goes to the end of the file
        indent, insert_at = 0, len(lines)
    elif start < end:
        indent = content[start].indent
        insert_at = content[end - 1].no + 1
    else:
        indent = parent_indent + step if parent_indent >= 0 else 0
        insert_at = content[start - 1].no + 1 if start > 0 else len(lines)
    new: list[str] = []
    for k, part in enumerate(parts[depth:]):
        pad = " " * (indent + k * step)
        new.append(f"{pad}{part}: {rendered}\n" if depth + k == len(parts) - 1 else f"{pad}{part}:\n")
    if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
        lines[insert_at - 1] += "\n"
    if depth == 0 and insert_at == len(lines) and lines and lines[-1].strip():
        new.insert(0, "\n")  # a new top-level section after the last one gets a blank line
    lines[insert_at:insert_at] = new
    return _verify("".join(lines), expected)


def delete_key(text: str, path: str | list[str]) -> str:
    """`text` without the key at dotted `path` (and its value). Unchanged when the key is absent."""
    parts = path.split(".") if isinstance(path, str) else list(path)
    data = _load(text)
    try:
        _get_path(data or {}, parts)
    except (KeyError, TypeError):
        return text
    expected = _expected_delete(data, parts)
    lines = text.splitlines(keepends=True)
    content = _scan(lines)
    found, _, _, _ = _locate(lines, content, parts)
    if found is None:
        raise UnsupportedYaml(f"`{'.'.join(parts)}` could not be found line by line; {EDIT_HINT}")
    stop = _block_end(content, found)
    first = content[found].no
    last = content[stop - 1].no
    if _VALUE_UNSAFE.match(split_comment(content[found].rest)[0] or " "):
        raise UnsupportedYaml(f"`{'.'.join(parts)}` uses an anchor or tag; {EDIT_HINT}")
    del lines[first:last + 1]
    return _verify("".join(lines), expected)


# ------------------------------------------------------------------ .env files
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
    from koi.config import parse_dotenv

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
    from koi.config import parse_dotenv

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


# ------------------------------------------------------------------ files
def atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    """Write via a temp file in the same directory and os.replace. `mode` (e.g. 0o600) is set before the
    data is written; without it an existing file keeps its mode (new files: 0o644)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _backup_name(path: Path) -> str:
    try:
        rel = path.resolve().relative_to(paths.config_dir().resolve())
        return "__".join(rel.parts)
    except ValueError:
        return path.name


def backup(path: Path) -> Path | None:
    """Copy `path` to state/config-backups/<UTC timestamp>-<name> (mode 600 for .env); keep the newest 20."""
    if not path.exists():
        return None
    d = paths.config_backups_dir()
    d.mkdir(parents=True, exist_ok=True)
    name = _backup_name(path)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = d / f"{stamp}-{name}"
    secret = path.suffix == ".env"
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if secret else 0o644)
    with os.fdopen(fd, "wb") as f, open(path, "rb") as src:
        shutil.copyfileobj(src, f)
    if secret:
        dest.chmod(0o600)
    prune_backups(name)
    return dest


def prune_backups(name: str, keep: int = KEEP_BACKUPS) -> None:
    d = paths.config_backups_dir()
    mine = sorted(p for p in d.iterdir() if p.is_file() and p.name.split("-", 1)[-1] == name)
    for old in mine[:-keep] if keep else mine:
        old.unlink()
