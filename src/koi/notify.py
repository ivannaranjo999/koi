"""Notifications: every message goes to the event log, and to the console."""

from __future__ import annotations

import sys

from koi import times
from koi.store import Store


class Notifier:
    def __init__(self, store: Store, echo: bool = True):
        self.store = store
        self.echo = echo

    def __call__(self, message: str, ticket_id: str | None = None, kind: str = "notice") -> None:
        self.store.event(kind, message, ticket_id)
        if self.echo:  # the event log keeps the time token; people read local time
            print(f"[koi] {times.localize(message)}", file=sys.stderr, flush=True)
