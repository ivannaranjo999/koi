"""Code in markdown: strips it, so examples are not read as real content, and edits only the text around it. Pure."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator

_FENCE = re.compile(r"^\s*(`{3,}(?=[^`]*$)|~{3,})(.*)$")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_HELD = re.compile("\0(\\d+)\0")


def _marked(lines: list[str]) -> Iterator[tuple[str, bool]]:
    """Each line with whether it belongs to a fenced code block (the fences included)."""
    fence = ""
    for ln in lines:
        m = _FENCE.match(ln)
        if fence:
            if m and m.group(1).startswith(fence) and not m.group(2).strip():
                fence = ""
            yield ln, True
        else:
            fence = m.group(1) if m else ""
            yield ln, bool(m)


def without_code(text: str) -> str:
    """The text without fenced code blocks and inline code: a `[[link]]` there is an example, not a link."""
    return "\n".join(_CODE_SPAN.sub(" ", ln) for ln, code in _marked(text.splitlines()) if not code)


def in_fence(lines: list[str], i: int) -> bool:
    """Whether line `i` belongs to a fenced code block."""
    return list(_marked(lines[:i + 1]))[i][1]


def has_nested(lines: list[str], i: int) -> bool:
    """Whether the line after `i` is indented deeper, so it belongs to the list entry on line `i`."""
    def indent(s: str) -> int:
        return len(s) - len(s.lstrip())
    return i + 1 < len(lines) and bool(lines[i + 1].strip()) and indent(lines[i + 1]) > indent(lines[i])


def edit_text(text: str, edit: Callable[[str, bool], str | None]) -> str:
    """`text` with `edit(line, has_nested)` applied to every line outside code blocks; None drops the line.
    Inline code is hidden from `edit` and comes back unchanged."""
    lines = text.split("\n")
    out: list[str] = []
    for i, (ln, code) in enumerate(_marked(lines)):
        if code:
            out.append(ln)
            continue
        held: list[str] = []

        def hold(m: re.Match[str]) -> str:
            held.append(m.group(0))
            return f"\0{len(held) - 1}\0"

        new = edit(_CODE_SPAN.sub(hold, ln), has_nested(lines, i))
        if new is not None:
            out.append(_HELD.sub(lambda m: held[int(m.group(1))], new))
    return "\n".join(out)
