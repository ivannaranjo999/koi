"""Telegram: a tiny Bot API transport and a polling bot that runs operator commands inside the engine loop.

Never log URLs or `str(exception)`: the URL contains the bot token. Only exception class names and HTTP
status codes are ever recorded.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Protocol

from koi import times
from koi import coauthor, gates, limit_reasons, ops, person_stop
from koi.views import cost as cost_view
from koi.dropped import StillDropped

BACKOFF_S = 60
MAX_AGE_S = 600
MAX_REPLY = 4000

HELP = """koi commands:
/status - board and state
/goal <text> - add an idea
/show T-3 - one ticket
/why T-3 - why koi did what it did
/retry T-3 [note] - send back to work
/done T-3 - mark done (not while it waits for your OK)
/pause [T-3] - pause koi or a ticket
/resume [T-3] - resume
/cost [today|week|month] - spend
/usage - subscription usage / budget
/digest - what happened and what is next
/release [X.Y.Z] - release the work branch (tag, push)
/stop - stop running agents and pause
/help - this list"""


class Transport(Protocol):
    def call(self, method: str, params: dict, timeout: float) -> Any: ...


class UrllibTransport:
    def __init__(self, token: str):
        self._token = token

    def call(self, method: str, params: dict, timeout: float = 5) -> Any:
        body = urllib.parse.urlencode(
            {k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in params.items()}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{self._token}/{method}", data=body)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        if not data.get("ok"):
            raise RuntimeError("telegram ok=false")
        return data.get("result")


def describe_error(e: Exception) -> str:
    """Class name (and HTTP status) only; never the message, which may hold the token."""
    if isinstance(e, urllib.error.HTTPError):
        return f"{type(e).__name__} {e.code}"
    return type(e).__name__


def parse(text: str) -> tuple[str, list[str]]:
    parts = text.strip().split()
    if not parts:
        return "", []
    cmd = parts[0].lstrip("/").split("@", 1)[0].lower()
    return cmd, parts[1:]


class TelegramBot:
    def __init__(self, engine, chat_ids: list[int], transport: Transport, clock=time.time):
        self.engine, self.chat_ids, self.transport, self.clock = engine, list(chat_ids), transport, clock
        self._backoff_until = 0.0

    @property
    def store(self):
        return self.engine.store

    def poll(self) -> None:
        if self.clock() < self._backoff_until:
            return
        try:
            params: dict[str, Any] = {"timeout": 0, "allowed_updates": ["message"]}
            offset = self.store.get("telegram_offset")
            if offset is not None:
                params["offset"] = int(offset)
            for update in self.transport.call("getUpdates", params, 5) or []:
                self.store.set("telegram_offset", str(update["update_id"] + 1))
                self._process(update.get("message") or {})
        except Exception as e:
            self.store.event("telegram_error", describe_error(e))
            self._backoff_until = self.clock() + BACKOFF_S

    def _process(self, msg: dict) -> None:
        text = msg.get("text")
        if not text:
            return
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id not in self.chat_ids:
            self.store.event("telegram_ignored", f"message from chat {chat_id}")
            return
        if self.clock() - msg.get("date", 0) > MAX_AGE_S:
            return
        try:
            reply = self.handle(text)
        except KeyError as e:
            reply = f"no such ticket: {str(e.args[0]).removeprefix('no ticket ')}" if e.args else "no such ticket"
        except StillDropped as e:  # koi's own sentence: safe to send
            reply = str(e)
        except Exception as e:
            reply = f"error: {type(e).__name__}"
        self.transport.call("sendMessage", {"chat_id": chat_id, "text": times.localize(reply)[:MAX_REPLY],
                                            "disable_web_page_preview": "true"}, 5)

    def _stops(self, tid: str) -> str:
        """What this koi will stop after the status change, to add to the answer."""
        return person_stop.notice(self.engine.cfg, self.engine.store, self.engine.board, tid, koi_runs=True)

    def handle(self, text: str) -> str:
        e = self.engine
        cmd, args = parse(text)
        if not text.strip().startswith("/"):
            cmd = ""
        rest = text.strip().split(None, 1)[1].strip() if len(text.split()) > 1 else ""
        if cmd == "status":
            g = e.budget.gate()
            return ops.status_text(e.cfg, e.store, e.board, running=True,
                                   usage=e.budget.usage() if hasattr(e.budget, "usage") else None,
                                   gate_info=ops.gate_info_of(g, e.cfg.billing.max_parallel, e.running_for_gate()),
                                   speed={"same_file": getattr(e, "file_capped", 0),
                                          "held": limit_reasons.held(e.reasons.all())})
        if cmd == "goal":
            return ops.create_goal(e.board, rest, requested_by=coauthor.local_identity(e.cfg.repo)) if rest else "usage: /goal <what you want built>"
        if cmd == "show":
            return ops.show_text(e.cfg, e.board, e.store, args[0]) if args else "usage: /show T-3"
        if cmd == "why":
            return ops.decisions_text(e.store, e.board.resolve(args[0]), 8) if args else "usage: /why T-3"
        if cmd == "retry":
            if not args:
                return "usage: /retry T-3 [note]"
            note = rest.split(None, 1)[1] if len(rest.split(None, 1)) > 1 else None
            return ops.retry(e.board, args[0], note=note, workflow=e.cfg.workflow)
        if cmd == "done":
            if not args:
                return "usage: /done T-3"
            return gates.skip_refusal(e.board.get(args[0])) or ops.mark_done(
                e.cfg, e.store, e.board, args[0], "marked done (telegram)") + self._stops(args[0])
        if cmd == "pause":
            return ops.pause(e.store, e.board, args[0] if args else None) + (self._stops(args[0]) if args else "")
        if cmd == "resume":
            return ops.resume(e.store, e.board, args[0] if args else None, workflow=e.cfg.workflow)
        if cmd == "cost":
            period = args[0].lower() if args else "month"
            if period not in ops.PERIODS:
                return f"usage: /cost [{'|'.join(ops.PERIODS)}]"
            return cost_view.phone(cost_view.data(e.cfg, e.store, e.board, period))
        if cmd == "usage":
            if not hasattr(e.budget, "usage"):  # API billing, or a project that never runs claude
                return e.budget.gate().reason
            return ops.usage_text(e.budget.usage(), e.cfg)
        if cmd == "digest":
            from koi import digest
            return digest.render(e.build_digest())
        if cmd == "release":
            return e.release_text(args[0] if args else None, by="telegram", wait=False)
        if cmd == "stop":
            n = e.stop_runs(pause=True)
            return f"stopped {n} run(s); koi is paused, /resume to continue"
        return HELP
