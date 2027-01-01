"""KEY=VALUE words of `koi set THING`: one parser for tickets, stages and roles."""
from __future__ import annotations

from typing import Callable, Collection


def parse(words: list[str], keys: Collection[str], usage: Callable[[str], None], may_be_empty: Collection[str] = (),
          as_typed: Collection[str] = (), repeated: Collection[str] = ()) -> dict:
    """The words as a dict; `usage` ends the command for a wrong key, a key given twice or an empty value. Runs of spaces
    become one, except for the keys `as_typed` (shell lines). A key in `repeated` may be given again: its value is a list."""
    out: dict = {}
    for word in words:
        key, eq, value = word.partition("=")
        if not eq or key not in keys:
            usage(f"{word!r} is not KEY=VALUE with one of these keys: {', '.join(keys)}")
        if key in out and key not in repeated:
            usage(f"{key} is given twice")
        value = value.strip() if key in as_typed else " ".join(value.split())
        if not value and key not in may_be_empty:
            usage(f"{key} must not be empty")
        if key in repeated:
            out.setdefault(key, []).append(value)
        else:
            out[key] = value
    return out


def names(value: str) -> list[str]:
    """`A,B` as a list, each name once; an empty value is an empty list."""
    return list(dict.fromkeys(n.strip() for n in value.split(",") if n.strip()))
