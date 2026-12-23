"""Static asset bundling for the dashboard. Standard library only.

The stylesheet lives in small files under static/css/ and is served as one bundle at /koi.css
(no @import, one request, fixed order). The page script lives in small files under static/js/ and is
served as one bundle at /app.js (one global scope, original statement order, no modules). Read on every
request so edits show without a restart.
"""

from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"
CSS_DIR = STATIC / "css"
JS_DIR = STATIC / "js"
JS_PARTS = ["core.js", "home.js", "board.js", "ticket.js", "settings.js", "workflow.js", "mcp.js", "data.js", "questions.js", "main.js"]
CSS_PARTS = ["tokens.css", "base.css", "components.css", "views.css"]


def css_bundle() -> bytes:
    """The parts of koi.css in order, each preceded by a separator comment."""
    out = []
    for part in CSS_PARTS:
        out.append(f"/* --- {part} --- */\n".encode())
        out.append((CSS_DIR / part).read_bytes())
    return b"".join(out)


def js_bundle() -> bytes:
    """The parts of app.js in order, each preceded by a separator comment."""
    out = []
    for part in JS_PARTS:
        out.append(f"// --- {part} ---\n".encode())
        out.append((JS_DIR / part).read_bytes())
    return b"".join(out)


def page_source() -> str:
    """index.html text plus the JS bundle: what tests grep when they assert on dashboard script text."""
    return (STATIC / "index.html").read_text() + "\n" + js_bundle().decode()
