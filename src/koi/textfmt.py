"""Terminal output for the koi CLI: docker-style tables, one time format, plain ASCII wherever output is not a terminal.

Rules (T-383, T-486): pipes, non-UTF-8 terminals and `TERM=dumb` get plain ASCII: no icons, emoji, arrows, middle dots
or typographic dashes. On a UTF-8 terminal (`symbols()`) the symbols and bars of docs/glance.md are allowed, always next
to their word or number. Lists are tables with UPPERCASE headers, columns two spaces apart, numbers right-aligned, long
text cut with "..." or wrapped so a line fits the width, ids and numbers whole, no trailing spaces; times are local
`YYYY-MM-DD HH:MM`; token counts and sizes are human (1.2M, 3.1MB). Machine output is `--json`.
`tests/test_cli_output.py` runs every command in a pipe and fails on a banned character.
"""
from __future__ import annotations

import codecs
import datetime as dt
import itertools
import os
import re
import shutil
import sys
import textwrap
import unicodedata
from typing import Iterable, Sequence

from koi import times

# Characters the CLI never prints itself in plain output (user text such as ticket titles is passed through by `plain`).
BANNED = "✔✓✗✘⚠·‖⑂◎○●◉⏳›‹→←⇢⇡↳…—–⚙🔧🤖✋📋📄🔗🐳💰🧪🔀🚀•⏸👥🚧"
_SWAP = {"→": "->", "←": "<-", "…": "...", "—": "-", "–": "-", "·": "-", "›": ">", "‹": "<", "✔": "ok", "✓": "ok",
         "✗": "x", "⚠": "!", "•": "-"}
_NUM = re.compile(r"^[-+]?[$]?[\d,.]+[%kKMGTB]*$|^-$")
_KEEP = re.compile(r"(?<!\S)(?:[A-Z][A-Z0-9]*-\d+|[-+]?[$]?\d[\d,.:]*[%kKMGTB]*)(?!\w)")  # never cut: ids and numbers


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


def symbols() -> bool:
    """Whether the symbols and bars of docs/glance.md may be printed: only on a UTF-8 terminal that is not `dumb`."""
    if not sys.stdout.isatty() or os.environ.get("TERM") == "dumb":
        return False
    try:
        return codecs.lookup(getattr(sys.stdout, "encoding", None) or "ascii").name == "utf-8"
    except LookupError:
        return False


def columns(text: str) -> int:
    """Terminal columns of `text`: wide characters (CJK, most emoji) take two, combining marks none."""
    if text.isascii():
        return len(text)
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _head(text: str, n: int) -> str:
    """The longest start of `text` that takes at most `n` columns."""
    used = 0
    for i, ch in enumerate(text):
        used += columns(ch)
        if used > n:
            return text[:i]
    return text


def pad(text: str, n: int, right: bool = False) -> str:
    """`ljust` or `rjust` that counts columns."""
    fill = " " * max(0, n - columns(text))
    return fill + text if right else text + fill


def _wrap(text: str, n: int) -> list[str]:
    """`textwrap.wrap` whose lines take at most `n` columns."""
    out = []
    for line in textwrap.wrap(text, n, break_on_hyphens=False):
        while columns(line) > n:
            cut = _head(line, n) or line[:1]
            out.append(cut.rstrip())
            line = line[len(cut):].lstrip()
        out.append(line)
    return out


def clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if columns(text) <= n else (_head(text, max(0, n - 3)) + "...")[:max(0, n)]


def _cut(text: str, n: int) -> str:
    """`clip` that never leaves half an id or number: it is dropped whole, or kept whole when nothing comes before it."""
    text = " ".join(text.split())
    if columns(text) <= n:
        return text
    end = len(_head(text, max(0, n - 3)))
    for m in _KEEP.finditer(text):
        if m.start() < end < m.end():
            return text[: m.start()] + "..." if m.start() else m.group() if len(m.group()) <= n else clip(text, n)
    return clip(text, n)


def _fit(widths: list[int], limit: int, groups: Sequence[tuple[Iterable[int], list[int]]]) -> list[int]:
    """`widths` made narrower until a line fits: group by group, the widest column of a group first, each down to
    its floor."""
    widths = list(widths)
    excess = sum(widths) + 2 * (len(widths) - 1) - limit
    for cols, floor in groups:
        while excess > 0 and (open_ := [i for i in cols if widths[i] > floor[i]]):
            widths[max(open_, key=lambda i: widths[i])] -= 1
            excess -= 1
    return widths


def table(headers: Sequence[str], rows: Iterable[Sequence], flex: int | None = None, max_width: int | None = None,
          right: Iterable[int] | None = None, shrink: Iterable[int] = (), wrap: Iterable[int] = ()) -> str:
    """Rows under UPPERCASE headers, two spaces between columns, no line wider than `max_width` (default: `width()`).
    Numeric-looking columns are right-aligned (or the indexes in `right`).

    A line that is too wide is narrowed in this order: column `flex` (usually a title) is cut to at least 16, the
    `shrink` columns are cut, the `wrap` columns continue on the next line, and last every other text column wraps
    too, so nothing the caller did not offer is lost; words are broken only when nothing else
    helps. Ids and numbers stay whole; only when they and the headers alone need more room does a line stay too wide."""
    heads = [h.upper() for h in headers]
    body = [["" if c is None else times.localize(str(c)) for c in r] for r in rows]
    n = len(heads)
    for r in body:
        r += [""] * (n - len(r))
    if flex is not None:
        for r in body:
            r[flex] = " ".join(r[flex].split())
    if right is None:
        right = {i for i in range(n) if body and all(_NUM.match(r[i] or "-") for r in body)
                 and any(r[i] not in ("", "-") for r in body)}
    right = set(right)
    widths = [max([len(heads[i])] + [columns(r[i]) for r in body]) for i in range(n)]
    limit = max_width or width()
    cut = [i for i in dict.fromkeys(([] if flex is None else [flex]) + list(shrink)) if i not in set(wrap)]
    if sum(widths) + 2 * (n - 1) > limit:
        whole = [max([len(heads[i])] + [len(m.group()) for r in body for m in _KEEP.finditer(r[i])]) for i in range(n)]
        word = [max([w] + [min(columns(x), 24) for r in body for x in r[i].split()]) for i, w in enumerate(whole)]
        first = [i for i in cut if i == flex]
        rest = [i for i in range(n) if i not in cut and i not in set(wrap)]
        widths = _fit(widths, limit, [(first, [max(w, 16) for w in whole]), ([i for i in cut if i != flex],
                                      [max(w, 8) for w in whole]), (list(wrap), word), (rest, word), (cut, whole),
                                      ([i for i in range(n) if i not in cut], whole)])
    out = []
    for r in [heads] + body:
        cells = [[_cut(c, widths[i])] if columns(c) > widths[i] and i in cut else
                 _wrap(c, widths[i]) if columns(c) > widths[i] else [c]
                 for i, c in enumerate(r)]
        for line in itertools.zip_longest(*cells, fillvalue=""):
            out.append("  ".join(pad(c, widths[i], i in right) for i, c in enumerate(line)).rstrip())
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


def duration(seconds: int | None) -> str:
    """`40 s`, `12 min`, `1 h 05 min`; "-" when unknown."""
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds} s"
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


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
