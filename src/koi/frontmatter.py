"""Fast, cached parsing of ticket front matter (T-391).

libyaml's C parser reads ticket headers about 8x faster than the pure-Python one (same result); koi lists every
ticket for most commands and each dashboard refresh, so this is most of their run time. Parsed headers are cached
by their exact text, so a changed file is always parsed again.
"""
from __future__ import annotations

import re
from typing import Any, Callable

import yaml

_FAST_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_HEADS: dict[str, dict[str, Any] | Exception] = {}  # header text -> parsed meta, or the parse error
_HEADS_MAX = 20000


def parse_head(head: str, plain: Callable[[Any], Any] = lambda v: v) -> dict[str, Any]:
    """The front matter of one ticket as a fresh dict; `plain` converts each top-level value (dates to text).
    Errors come from the pure-Python parser so broken-ticket messages and line numbers stay the same."""
    hit = _HEADS.get(head)
    if hit is None:
        try:
            meta = yaml.load(head, Loader=_FAST_LOADER) or {}
        except yaml.YAMLError:
            try:
                meta = yaml.safe_load(head) or {}
            except yaml.YAMLError as e:
                meta = _load_repaired(head) or e  # T-376: the original error (with its line) if repair fails
        if not isinstance(meta, (dict, Exception)):
            meta = ValueError("ticket front matter must be a mapping")
        if isinstance(meta, dict):
            meta = {k: plain(v) for k, v in meta.items()}
        if len(_HEADS) >= _HEADS_MAX:
            _HEADS.clear()
        _HEADS[head] = hit = meta
    if isinstance(hit, Exception):
        raise hit
    return _copy(hit)  # callers may change a ticket's meta; the cached one stays as parsed


def _copy(v: Any) -> Any:
    """A copy of parsed YAML (dicts, lists, scalars); 3x faster than copy.deepcopy for ticket headers."""
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


_KEY_LINE = re.compile(r"^([A-Za-z_][\w-]*):[ \t]+(\S.*)$")


def repair_head(head: str) -> tuple[str, list[str]]:
    """Quote single-line top-level values that are not valid YAML on their own (an unquoted `a: b` text, T-376).
    Returns the new header text and the repaired keys. Block values, lists and nested maps are never touched."""
    lines = head.split("\n")
    fixed: list[str] = []
    for i, line in enumerate(lines):
        m = _KEY_LINE.match(line)
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if m and not nxt[:1] in (" ", "\t") and not nxt.startswith("- "):
            try:
                yaml.safe_load(line)
            except yaml.YAMLError:
                value = m.group(2).strip()
                if value[:1] in "|>" or value[:1] in "[{\"'":
                    continue  # a block scalar, flow value or half-quoted string: a real syntax error
                lines[i] = f"{m.group(1)}: " + yaml.safe_dump(value, default_style='"', allow_unicode=True, width=10**6).split("\n")[0]
                fixed.append(m.group(1))
    return "\n".join(lines), fixed


def _load_repaired(head: str) -> dict[str, Any] | None:
    text, fixed = repair_head(head)
    if not fixed:
        return None
    try:
        meta = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return None
    return meta if isinstance(meta, dict) else None
