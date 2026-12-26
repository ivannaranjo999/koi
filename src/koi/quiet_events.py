"""Repeated events: a message that says the same as the last one is written again only after an hour.

The caller gives the key, what makes two messages the same (e.g. the sentence without its numbers). The last key
and its time are in the state store (`quiet:<kind>[:<slot>]`), so a restart of koi does not repeat the message.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

REPEAT_S = 3600
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


def without_numbers(text: str) -> str:
    """The sentence with every number (also those in times) replaced by `#`: the same reason stays the same text."""
    return _NUMBER.sub("#", text)


def recent(ts: str | None, now: dt.datetime) -> bool:
    """`ts` (ISO UTC) is less than an hour ago. An unreadable time or one in the future is not."""
    try:
        return 0 <= (now - dt.datetime.fromisoformat(str(ts))).total_seconds() < REPEAT_S
    except (ValueError, TypeError):
        return False


def _state_key(kind: str, slot: str) -> str:
    return f"quiet:{kind}:{slot}" if slot else f"quiet:{kind}"


def event(store: Any, kind: str, key: str, message: str, ticket_id: str | None = None, *, slot: str = "",
          now: dt.datetime | None = None) -> bool:
    """Write the event unless the last one of this kind and slot had the same key within the hour; True when written.
    `slot` separates messages of one kind that go on side by side (e.g. one per tool)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        last = json.loads(store.get(_state_key(kind, slot)) or "{}")
        if last.get("key") == key and recent(last.get("ts"), now):
            return False
    except (ValueError, AttributeError):
        pass  # unreadable: write it
    store.event(kind, message, ticket_id)
    store.set(_state_key(kind, slot), json.dumps({"key": key, "ts": now.isoformat()}))
    return True


def forget(store: Any, kind: str, slot: str = "") -> None:
    """The condition is over: the next message is written even when it says the same."""
    if store.get(_state_key(kind, slot)) is not None:
        store.set(_state_key(kind, slot), None)
