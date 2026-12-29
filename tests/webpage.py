"""The dashboard's page as text, for tests that look for script text."""

from __future__ import annotations

from koi.web import assets


def page_source() -> str:
    """index.html plus the JS bundle."""
    return (assets.STATIC / "index.html").read_text() + "\n" + assets.js_bundle().decode()
