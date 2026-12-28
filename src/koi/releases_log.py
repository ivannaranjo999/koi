"""The last versions koi published, with their time, kept in the store for the dashboard's "Released" list, so it
needs no git. Written where every tag is published (`Engine._complete_publish`), automatic and manual alike."""

from __future__ import annotations

import json

KEY = "releases"
KEEP = 5


def recent(store) -> list[dict]:
    """[{tag, at}], newest first; `at` is an ISO time with its zone."""
    try:
        return json.loads(store.get(KEY) or "[]")
    except ValueError:
        return []


def note(store, tag: str, at: str) -> None:
    """Also safe to run twice for one tag (a release that was cut off is completed again)."""
    others = [r for r in recent(store) if r["tag"] != tag]
    store.set(KEY, json.dumps([{"tag": tag, "at": at}, *others][:KEEP]))
