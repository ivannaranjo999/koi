"""Code in markdown: strips it, so examples are not read as real content. Pure."""
from __future__ import annotations

import re

_FENCE = re.compile(r"^\s*(`{3,}(?=[^`]*$)|~{3,})(.*)$")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def without_code(text: str) -> str:
    """The text without fenced code blocks and inline code: a `[[link]]` there is an example, not a link."""
    out: list[str] = []
    fence = ""
    for ln in text.splitlines():
        m = _FENCE.match(ln)
        if fence:
            if m and m.group(1).startswith(fence) and not m.group(2).strip():
                fence = ""
        elif m:
            fence = m.group(1)
        else:
            out.append(_CODE_SPAN.sub(" ", ln))
    return "\n".join(out)
