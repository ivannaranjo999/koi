"""The events of the Gemini CLI for `koi.feed`: its tool names as the calls `feed_words` knows how to say."""

from __future__ import annotations

import re

from koi.feed_words import as_dict

# Gemini's tool -> the name feed_words knows, and {its argument: Gemini's}
TOOLS = {
    "run_shell_command": ("Bash", {"command": "command", "description": "description"}),
    "read_file": ("Read", {"file_path": "file_path"}),
    "write_file": ("Write", {"file_path": "file_path", "content": "content"}),
    "replace": ("Edit", {"file_path": "file_path", "old_string": "old_string", "new_string": "new_string"}),
    "list_directory": ("LS", {}),
    "glob": ("Glob", {"pattern": "pattern"}),
    "search_file_content": ("Grep", {"pattern": "pattern"}),
    "grep_search": ("Grep", {"pattern": "pattern"}),
    "google_web_search": ("WebSearch", {"query": "query"}),
    "web_fetch": ("WebFetch", {"url": "url"}),
    "write_todos": ("TodoWrite", {}),
}
_URL = re.compile(r"https?://[^\s\"'<>)]+")


def is_event(ev: dict) -> bool:
    """Whether Gemini wrote this event: the types only it has. Its `error` looks like Codex's, so `feed.read` gives
    this module everything after the first of these."""
    kind = ev.get("type")
    return kind in ("init", "message", "tool_use", "tool_result") or (
        kind == "result" and "status" in ev and "subtype" not in ev)


def _call(name: str, args: dict) -> tuple[str, dict]:
    if name not in TOOLS:
        return name, args
    known, keys = TOOLS[name]
    if name == "web_fetch" and "url" not in args:  # the address stands inside a prompt
        found = _URL.search(str(args.get("prompt") or ""))
        args = {"url": found.group(0)} if found else {}
    return known, {ours: args[theirs] for ours, theirs in keys.items() if theirs in args}


class GeminiFeed:
    """Adds Gemini's events to a `feed._Reader`; it remembers the message that is still being streamed."""

    def __init__(self, reader) -> None:
        self.reader = reader
        self.said: tuple[int, str] | None = None  # (line of its first delta, text so far)

    def _say(self, at: int, text: str, delta: bool) -> None:
        if self.said and delta:
            at, before = self.said
            text = before + text
            if before.strip():
                self.reader.items.pop()  # the shorter version of the same sentence
        self.said = (at, text) if delta else None
        self.reader.say(at, text)

    def read(self, at: int, ev: dict) -> None:
        """Add one event; unknown ones are skipped."""
        kind, reader = ev.get("type"), self.reader
        if kind == "message" and ev.get("role") == "assistant":
            text = ev.get("content")
            return self._say(at, text if isinstance(text, str) else "", bool(ev.get("delta")))
        if kind in ("message", "tool_use", "tool_result", "error", "result"):
            self.said = None
        if kind == "tool_use":
            reader.call(at, ev.get("tool_id"), *_call(str(ev.get("tool_name") or ""), as_dict(ev.get("parameters"))))
        elif kind == "tool_result":
            failed = ev.get("status") == "error"
            why = as_dict(ev.get("error")).get("message")
            reader.answer(ev.get("tool_id"), (why if failed else None) or ev.get("output") or "", failed)
        elif kind == "error":
            what = "a warning" if ev.get("severity") == "warning" else "an error"
            reader.end(at, False, f"Gemini reported {what}", ev.get("message"))
        elif kind == "result":
            stats, ok = as_dict(ev.get("stats")), ev.get("status") == "success"
            reader.usage[str(at)] = sum(v for k in ("input_tokens", "output_tokens") if isinstance(v := stats.get(k), int))
            reader.end(at, ok, "Finished" if ok else "Stopped", as_dict(ev.get("error")).get("message") or ev.get("status"))
