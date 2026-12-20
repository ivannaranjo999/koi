"""Static asset bundling for the dashboard. Standard library only.

The stylesheet lives in small files under static/css/ and is served as one bundle at /koi.css
(no @import, one request, fixed order). Read on every request so edits show without a restart.
"""

from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"
CSS_DIR = STATIC / "css"
CSS_PARTS = ["tokens.css", "base.css", "components.css", "views.css"]


def css_bundle() -> bytes:
    """The parts of koi.css in order, each preceded by a separator comment."""
    out = []
    for part in CSS_PARTS:
        out.append(f"/* --- {part} --- */\n".encode())
        out.append((CSS_DIR / part).read_bytes())
    return b"".join(out)
