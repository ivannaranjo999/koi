"""Notifications. Everything goes to the event log; Telegram too when configured."""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request

from koi import times
from koi.store import Store


class Notifier:
    def __init__(self, store: Store, chat_ids: list[int], echo: bool = True):
        self.store = store
        self.chat_ids = chat_ids
        self.echo = echo

    @property
    def token(self) -> str | None:
        return os.environ.get("TELEGRAM_BOT_TOKEN")

    def __call__(self, message: str, ticket_id: str | None = None, kind: str = "notice", push: bool = True) -> None:
        self.store.event(kind, message, ticket_id)
        message = times.localize(message)  # the event log keeps the token; people read local time
        if self.echo:
            print(f"[koi] {message}", file=sys.stderr, flush=True)
        if push and self.token and self.chat_ids:
            for chat in self.chat_ids:
                self._send(chat, message)

    def private(self, messages: list[str], skip: set[int]) -> None:
        """Telegram only, for sign-in codes: never in the event log or on the terminal. `skip`: chats that have them."""
        for chat in self.chat_ids if self.token else []:
            if chat not in skip:
                for message in messages:
                    self._send(chat, message)

    def _send(self, chat_id: int, text: str) -> None:
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": f"🐟 {text}"[:4000], "disable_web_page_preview": "true"})
        req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/sendMessage", data=data.encode())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                json.load(resp)
        except Exception as e:  # never let a notification failure stop the factory
            self.store.event("notify_error", f"telegram: {type(e).__name__}")
