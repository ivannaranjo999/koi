"""The events of the GitHub Copilot CLI for `koi.feed`: its tool names as the calls `feed_words` knows how to say."""

from __future__ import annotations

from koi.feed_words import as_dict

# Copilot's tool -> the name feed_words knows, and {its argument: Copilot's}
TOOLS = {
    "bash": ("Bash", {"command": "command", "description": "description"}),
    "view": ("Read", {"file_path": "path"}),
    "edit": ("Edit", {"file_path": "path", "old_string": "old_str", "new_string": "new_str"}),
    "create": ("Write", {"file_path": "path", "content": "file_text"}),
    "grep": ("Grep", {"pattern": "pattern"}),
    "rg": ("Grep", {"pattern": "pattern"}),
    "glob": ("Glob", {"pattern": "pattern"}),
    "web_fetch": ("WebFetch", {"url": "url"}),
    "web_search": ("WebSearch", {"query": "query"}),
    "task": ("Task", {"description": "description"}),
}


def is_event(ev: dict) -> bool:
    """Whether Copilot wrote this event; Codex's types have dots too (`item.`, `turn.`, `thread.`)."""
    kind = str(ev.get("type"))
    return kind.startswith(("assistant.", "tool.", "session.")) or (kind == "result" and "sessionId" in ev)


def _call(name: str, args: dict) -> tuple[str, dict]:
    if name not in TOOLS:
        return name, args
    known, keys = TOOLS[name]
    return known, {ours: args[theirs] for ours, theirs in keys.items() if theirs in args}


def _answer(data: dict) -> object:
    """The text of a finished call: `result` is a string or an object with `content`, `error` one with `message`."""
    result, error = data.get("result"), data.get("error")
    text = result.get("content") if isinstance(result, dict) else result
    return text or as_dict(error).get("message") or (error if isinstance(error, str) else "")


def read(reader, at: int, ev: dict) -> None:
    """Add one event to a `feed._Reader`; unknown ones are skipped."""
    kind, data = ev.get("type"), as_dict(ev.get("data"))
    if kind == "result":
        code = ev.get("exitCode")
        ok = code == 0 and not isinstance(code, bool)
        return reader.end(at, ok, "Finished" if ok else "Stopped", f"exit code {code}")
    if kind == "session.error":
        return reader.end(at, False, "Copilot reported an error", data.get("message"))
    if kind == "assistant.message" and isinstance(data.get("outputTokens"), int):
        reader.usage[str(at)] = data["outputTokens"]
    if data.get("parentToolCallId"):
        return  # a helper agent's own steps: its call is the line
    if kind == "assistant.message":
        reader.say(at, data.get("content"))
    elif kind == "assistant.reasoning":
        reader.think(at, data.get("content"))
    elif kind == "tool.execution_start":
        reader.call(at, data.get("toolCallId"), *_call(str(data.get("toolName") or ""), as_dict(data.get("arguments"))))
    elif kind == "tool.execution_complete":
        reader.answer(data.get("toolCallId"), _answer(data), data.get("success") is False)
