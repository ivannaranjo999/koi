"""KEY=VALUE words of `koi set THING`: one parser for tickets, stages and roles."""
from __future__ import annotations

from typing import Callable, Collection


def parse(words: list[str], keys: Collection[str], usage: Callable[[str], None], may_be_empty: Collection[str] = ()) -> dict[str, str]:
    """The words as a dict; `usage` ends the command for a wrong key, a key given twice or an empty value."""
    out: dict[str, str] = {}
    for word in words:
        key, eq, value = word.partition("=")
        if not eq or key not in keys:
            usage(f"{word!r} is not KEY=VALUE with one of these keys: {', '.join(keys)}")
        if key in out:
            usage(f"{key} is given twice")
        out[key] = " ".join(value.split())
        if not out[key] and key not in may_be_empty:
            usage(f"{key} must not be empty")
    return out


def names(value: str) -> list[str]:
    """`A,B` as a list, each name once; an empty value is an empty list."""
    return list(dict.fromkeys(n.strip() for n in value.split(",") if n.strip()))
