"""Ideas koi did not file (a cap is reached, or a person dropped the idea): one event per pass, a count for the digest.

The state key `ideas_skipped` holds, per idea key, why it was skipped, when koi last saw it and when an event last
said so. No AI.
"""
from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from typing import Any, Iterable

from koi import quiet_events

STATE_KEY = "ideas_skipped"
KEEP = dt.timedelta(days=7)  # ideas not seen for longer are forgotten
REASONS = {"capped_open": "open cap reached", "capped_day": "daily cap reached", "suppressed": "dropped before"}


def text(actions: Iterable[str]) -> str:
    """`35 ideas skipped: open cap reached`; with several reasons each one has its count. "" without any."""
    counts = Counter(actions)
    total = sum(counts.values())
    if not total:
        return ""
    words = [(REASONS.get(a, a), n) for a, n in counts.most_common()]
    why = words[0][0] if len(words) == 1 else ", ".join(f"{n} {w}" for w, n in words)
    return f"{total} idea{'' if total == 1 else 's'} skipped: {why}"


def _load(store: Any) -> dict[str, dict]:
    try:
        rows = json.loads(store.get(STATE_KEY) or "{}")
        return {k: r for k, r in rows.items() if isinstance(r, dict)}
    except (ValueError, AttributeError):
        return {}


def _seen_after(row: dict, since: dt.datetime) -> bool:
    try:
        return dt.datetime.fromisoformat(str(row.get("seen"))) >= since
    except (ValueError, TypeError):
        return False


def record(store: Any, skipped: dict[str, str], filed: Iterable[str] = (), now: dt.datetime | None = None) -> bool:
    """Note one pass: `skipped` = idea key -> action, `filed` = keys that have a ticket now. Writes one
    `idea_skipped` event when an idea is new, has another reason, or was last told an hour ago; True when written."""
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = _load(store)
    gone = [k for k in filed if k in rows and k not in skipped]
    if not skipped and not gone:
        return False
    news = any(k not in rows or rows[k].get("why") != why or not quiet_events.recent(rows[k].get("told"), now)
               for k, why in skipped.items())
    for k in gone:
        del rows[k]
    for k, why in skipped.items():
        told = now.isoformat() if news else rows[k].get("told")
        rows[k] = {"why": why, "seen": now.isoformat(), "told": told}
    if news:
        store.event("idea_skipped", text(skipped.values()))
    store.set(STATE_KEY, json.dumps({k: r for k, r in rows.items() if _seen_after(r, now - KEEP)}))
    return news


def since(store: Any, start: dt.datetime) -> str:
    """The sentence for the ideas skipped at or after `start`, each idea counted once; "" without any."""
    return text(str(r.get("why")) for r in _load(store).values() if _seen_after(r, start))
