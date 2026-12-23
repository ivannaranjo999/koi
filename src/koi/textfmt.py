"""Terminal output for the koi CLI: plain ASCII, docker-style tables, one time format.

Rules (T-383): no icons, emoji, arrows, middle dots or typographic dashes in CLI output; lists are tables with
UPPERCASE headers, columns two spaces apart, numbers right-aligned, long text cut with "...", no trailing
spaces; times are local `YYYY-MM-DD HH:MM`; token counts and sizes are human (1.2M, 3.1MB). Machine output is
`--json`. `tests/test_cli_output.py` runs every command and fails on a banned character.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import sys
from typing import Iterable, Sequence

from koi import times

# Characters the CLI never prints itself (user text such as ticket titles is passed through by `plain`).
BANNED = "✔✓✗✘⚠·‖⑂◎○●◉⏳›‹→←⇢⇡↳…—–⚙🔧🤖✋📋📄🔗🐳💰🧪🔀🚀•⏸👥🚧"
_SWAP = {"→": "->", "←": "<-", "…": "...", "—": "-", "–": "-", "·": "-", "›": ">", "‹": "<", "✔": "ok", "✓": "ok",
         "✗": "x", "⚠": "!", "•": "-"}
_NUM = re.compile(r"^[-+]?[$]?[\d,.]+[%kKMGTB]*$|^-$")


def plain(text: str) -> str:
    """Text from older helpers made ASCII-clean: arrows and dashes become their ASCII form, icons are dropped."""
    text = times.localize(str(text))
    out = []
    for ch in text:
        if ch in _SWAP:
            out.append(_SWAP[ch])
        elif ch in BANNED:
            continue
        else:
            out.append(ch)
    return re.sub(r"  +", " ", "".join(out)).strip() if any(c in BANNED for c in text) else "".join(out)


def width() -> int:
    """Terminal width; 120 when output is not a terminal (pipes keep whole lines, only titles are cut)."""
    return shutil.get_terminal_size((120, 24)).columns if sys.stdout.isatty() else 120


def clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else (text[: max(0, n - 3)] + "...")[:n]


def table(headers: Sequence[str], rows: Iterable[Sequence], flex: int | None = None, max_width: int | None = None,
          right: Iterable[int] | None = None) -> str:
    """Rows under UPPERCASE headers, two spaces between columns. Numeric-looking columns are right-aligned
    (or the indexes in `right`). Column `flex` (usually a title) is cut so the line fits `max_width`."""
    heads = [h.upper() for h in headers]
    body = [["" if c is None else times.localize(str(c)) for c in r] for r in rows]
    n = len(heads)
    for r in body:
        r += [""] * (n - len(r))
    if flex is not None:
        limit = max_width or width()
        others = sum(max([len(heads[i])] + [len(r[i]) for r in body]) for i in range(n) if i != flex) + 2 * (n - 1)
        room = max(len(heads[flex]), 16, limit - others)
        for r in body:
            r[flex] = clip(r[flex], room)
    widths = [max([len(heads[i])] + [len(r[i]) for r in body]) for i in range(n)]
    if right is None:
        right = {i for i in range(n) if body and all(_NUM.match(r[i] or "-") for r in body)
                 and any(r[i] not in ("", "-") for r in body)}
    right = set(right)
    out = []
    for r in [heads] + body:
        cells = [(r[i].rjust(widths[i]) if i in right else r[i].ljust(widths[i])) for i in range(n)]
        out.append("  ".join(cells).rstrip())
    return "\n".join(out)


def kv(pairs: Iterable[tuple[str, object]], indent: str = "") -> str:
    """`Key:  value` lines with the values aligned; a list value continues on aligned lines; None is skipped."""
    items = [(k, v) for k, v in pairs if v is not None]
    if not items:
        return ""
    w = max(len(k) for k, _ in items) + 2
    out = []
    for k, v in items:
        vals = [times.localize(str(x)) for x in (v if isinstance(v, (list, tuple)) else [v])]
        vals = vals or ["-"]
        out.append(f"{indent}{(k + ':').ljust(w)}{vals[0]}".rstrip())
        out += [f"{indent}{' ' * w}{x}".rstrip() for x in vals[1:]]
    return "\n".join(out)


def when(value, date_only: bool = False) -> str:
    """Local `YYYY-MM-DD HH:MM` from an ISO string or datetime; "-" when missing or unreadable."""
    if value in (None, ""):
        return "-"
    try:
        d = value if isinstance(value, dt.datetime) else dt.datetime.fromisoformat(str(value))
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone().strftime("%Y-%m-%d" if date_only else "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value)


def human(n, unit: str = "") -> str:
    """1234567 -> 1.2M (tokens); with unit "B": 3264644 -> 3.1MB."""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "-"
    for suffix, size in (("T", 1e12), ("G", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(n) >= size:
            if unit == "B":
                suffix = suffix.upper()
            v = n / size
            return f"{v:.1f}{suffix}{unit}" if v < 100 else f"{v:.0f}{suffix}{unit}"
    return f"{n:.0f}{unit}"


def size_text(size: float) -> str:
    """Bytes as `512 B`, `3 MB` or `1.2 GB`."""
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def usd(v) -> str:
    try:
        return f"${float(v or 0):.2f}"
    except (TypeError, ValueError):
        return "-"


def section(title: str, body: str) -> str:
    """An UPPERCASE heading over a block; empty body gives ""."""
    head, sep, rest = title.partition(" (")
    return f"{head.upper()}{sep}{rest}\n{body}" if body else ""


def empty(note: str) -> int:
    """No rows: a short note on stderr (stdout stays clean for scripts); returns exit code 0."""
    print(note, file=sys.stderr)
    return 0
