"""How a ticket id is written (T-127): `T-` and the plain number (T-1, T-23, T-14233). Pure, no board import.

Older koi versions padded to three digits (T-007). Those tickets keep their id for good, because branches, commits,
run folders and the database name them. `Board.resolve` finds the id a ticket really has from any spelling."""
from __future__ import annotations

import re
from typing import Any, Callable

REFS = ("parent", "depends_on", "ships_with", "caused_by")  # header fields that name other tickets
ID = re.compile(r"^T-(\d+)")
_TYPED = re.compile(r"(?:T-?)?(\d+)", re.ASCII)


def format_id(number: int) -> str:
    return f"T-{number}"


def number(tid: str) -> int:
    """The number of an id or a file name that starts with one; 0 when there is none."""
    m = ID.match(tid)
    return int(m.group(1)) if m else 0


def normalize_id(tid: str) -> str:
    """`3`, `t3` and `t-3` become `T-3`; digits stay as typed (`T-003`). Text that is no id only gets upper case.
    To find a ticket use `Board.resolve`: it also knows the padded ids of older tickets."""
    tid = tid.strip().upper()
    m = _TYPED.fullmatch(tid)
    return f"T-{m.group(1)}" if m else tid


def spellings(tid: str) -> list[str]:
    """Every way koi ever wrote this ticket's id, the padded one first (the order of the file names)."""
    m = _TYPED.fullmatch(tid.strip().upper())
    if not m:
        return [normalize_id(tid)]
    n = int(m.group(1))
    return list(dict.fromkeys((f"T-{n:03d}", format_id(n))))


def sort_key(tid: str) -> tuple[int, str]:
    """Sort ids by number: T-9 before T-10."""
    return number(tid), tid


def link_refs(meta: dict[str, Any], resolve: Callable[[str], str]) -> None:
    """Write the ids of other tickets in a header the way those tickets write them, so ids compare as text."""
    def real(ref: Any) -> Any:
        tid = normalize_id(str(ref))
        return resolve(tid) if re.fullmatch(r"T-\d+", tid) else ref

    for key in REFS:
        if raw := meta.get(key):
            meta[key] = [real(r) for r in raw] if isinstance(raw, list) else real(raw)
