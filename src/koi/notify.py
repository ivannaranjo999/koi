"""Notifications. Everything goes to the event log; Telegram too when configured."""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request

from koi import config, times
from koi.store import Store


# About the machine or the account, not about one project: the push names no project.
SHARED = {"pause", "resume", "usage_stop", "budget", "infra", "self_update"}


class Notifier:
    def __init__(self, store: Store, chat_ids: list[int], echo: bool = True, project: str = ""):
        self.project = project
        self.store = store
        self.chat_ids = chat_ids
        self.echo = echo

    @property
    def token(self) -> str | None:
        return os.environ.get("TELEGRAM_BOT_TOKEN")

    def __call__(self, message: str, ticket_id: str | None = None, kind: str = "notice", push: bool = True,
                 short: str = "") -> None:
        """`short` (`koi.push_text`) is what Telegram gets; the event log and the console keep the whole `message`."""
        self.store.event(kind, message, ticket_id)
        message = times.localize(message)  # the event log keeps the token; people read local time
        if self.echo:
            print(f"[koi] {message}", file=sys.stderr, flush=True)
        if push and self.token and self.chat_ids:
            for chat in self.chat_ids:
                if short:
                    self._send(chat, times.localize(self._named(short, kind)), mark="")
                else:
                    self._send(chat, message)

    def _named(self, short: str, kind: str) -> str:
        """The short text; with several projects its first line ends with the project, as ticket ids repeat."""
        if not self.project or kind in SHARED or len(config.projects()) < 2:
            return short
        first, nl, rest = short.partition("\n")
        return f"{first} · {self.project}{nl}{rest}"

    def private(self, messages: list[str], skip: set[int]) -> None:
        """Telegram only, for sign-in codes: never in the event log or on the terminal. `skip`: chats that have them."""
        for chat in self.chat_ids if self.token else []:
            if chat not in skip:
                for message in messages:
                    self._send(chat, message)

    def _send(self, chat_id: int, text: str, mark: str = "🐟 ") -> None:
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": f"{mark}{text}"[:4000], "disable_web_page_preview": "true"})
        req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/sendMessage", data=data.encode())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                json.load(resp)
        except Exception as e:  # never let a notification failure stop the factory
            self.store.event("notify_error", f"telegram: {type(e).__name__}")
