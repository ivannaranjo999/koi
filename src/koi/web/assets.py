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
JS_PARTS = ["core.js", "markdown.js", "glance.js", "speed.js", "lists.js", "home.js", "needs.js", "ruleneed.js", "deps.js", "queue.js", "groups.js", "board.js", "donecol.js", "ticket.js", "tickettimes.js", "runcontrol.js", "runfeed.js", "drop.js", "water.js", "fish.js", "pondroom.js", "pondlabels.js", "pondflow.js", "pondloop.js", "pond.js", "sentence.js", "summary.js", "data.js", "gates.js", "holds.js", "pictures.js", "kai.js", "phone.js", "barsheet.js", "shell.js", "toolpick.js", "main.js"]
CSS_PARTS = ["fonts.css", "tokens.css", "base.css", "components.css", "glance.css", "views.css", "board.css", "groups.css", "ticket.css", "tickettimes.css", "runfeed.css", "markdown.css", "home.css", "pond.css", "summary.css", "shell.css", "phonebar.css", "kai.css", "press.css"]

VENDOR_DIR = STATIC / "vendor"
# Third-party files: the page's fonts and the kAI panel (static/vendor/README.md). Only these names are ever read from disk.
PAGE_FONTS = ("Newsreader.woff2", "SchibstedGrotesk.woff2")  # also served before pairing: the pairing page uses them
VENDOR = {
    "xterm.js": "text/javascript; charset=utf-8",
    "addon-fit.js": "text/javascript; charset=utf-8",
    "xterm.css": "text/css; charset=utf-8",
    "JetBrainsMono-Regular.woff2": "font/woff2",
    "JetBrainsMono-Bold.woff2": "font/woff2",
    "NerdSymbols.woff2": "font/woff2",
    **{name: "font/woff2" for name in PAGE_FONTS},
}


def vendor_file(name: str) -> tuple[bytes, str] | None:
    """(body, content type) of a listed vendor file, None for any other name."""
    ctype = VENDOR.get(name)
    return ((VENDOR_DIR / name).read_bytes(), ctype) if ctype else None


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
