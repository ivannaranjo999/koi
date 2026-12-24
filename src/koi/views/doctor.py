"""`koi doctor` as short rows (docs/glance.md): problems first, each fix whole on its own line, passed checks in one."""
from __future__ import annotations

import textwrap

from koi import glance, textfmt

_SYMBOL = {"fail": "failed", "warn": "you", "ok": "ok"}  # check status -> key of glance.SYMBOLS


def render(checks: list, show_all: bool = False) -> str:
    """`checks`: `doctor.Check` rows. A fix is never wrapped or cut, so that a command in it can be copied."""
    unicode = textfmt.symbols()
    bad = sorted((c for c in checks if not c.ok), key=lambda c: c.status != "fail")
    passed = [c for c in checks if c.ok]
    shown = bad + (passed if show_all else [])
    name_width = max((len(c.name) for c in shown), default=0)

    def head(status: str) -> str:
        return f"{glance.symbol(_SYMBOL[status], unicode)} {status:<4}  "

    indent = len(head("ok"))
    out = []
    for c in shown:
        left = f"{head(c.status)}{c.name:<{name_width}}  "
        found = textwrap.wrap(" ".join(textfmt.plain(c.detail).split()) or "-",
                              max(20, textfmt.width() - len(left)), break_long_words=False, break_on_hyphens=False)
        out.append((left + found[0]).rstrip())
        out += [" " * len(left) + line for line in found[1:]]
        if not c.ok and c.fix:
            first, *more = textfmt.plain(c.fix).splitlines()
            out.append(f"{' ' * indent}fix: {first}")
            out += [f"{' ' * (indent + 5)}{line}" for line in more]
    if passed and not show_all:
        out.append(_passed([c.name for c in passed], head("ok")))
    return "\n".join(out)


def _passed(names: list[str], head: str) -> str:
    """`ok    12 ok: repo, remote, ... (koi doctor -a lists them)` on one line; only whole names are shown."""
    start, end = f"{head}{len(names)} ok: ", " (koi doctor -a lists them)"
    room = textfmt.width() - len(start) - len(end)
    kept = list(names)
    while kept and len(", ".join(kept) + ("" if len(kept) == len(names) else " ...")) > room:
        kept.pop()
    listed = ", ".join(kept) + ("" if len(kept) == len(names) else " ...")
    return start + listed.strip() + end
