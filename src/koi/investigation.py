"""The planner's investigation (T-392): `out/investigation.md` becomes `## Investigation` in the ticket. Pure functions."""

from __future__ import annotations

import re
from pathlib import Path

MAX_CHARS = 8000
RESOLUTIONS = ("not_a_bug",)
_SECTION = re.compile(r"^## Investigation[ \t]*\n.*?(?=^## |\Z)", re.S | re.M)
_HEADING = re.compile(r"^##(?!#)", re.M)


def read(out_dir: Path) -> str | None:
    """The stripped text of out/investigation.md (capped), or None when missing or empty."""
    try:
        text = (Path(out_dir) / "investigation.md").read_text(errors="replace").strip()
    except OSError:
        return None
    if not text:
        return None
    return text[:MAX_CHARS].rstrip() + "\n(cut)" if len(text) > MAX_CHARS else text


def with_section(body: str, text: str) -> str:
    """Insert or replace the `## Investigation` section, before `## Log` when there is one."""
    section = "## Investigation\n" + _HEADING.sub("###", text.strip()) + "\n\n"
    body = _SECTION.sub("", body)
    m = re.search(r"^## Log\b", body, re.M)
    if m:
        return body[:m.start()].rstrip("\n") + "\n\n" + section + body[m.start():]
    return body.rstrip("\n") + "\n\n" + section.rstrip("\n") + "\n"


def normalize_resolution(raw: object) -> str | None:
    value = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    return value if value in RESOLUTIONS else None
