"""The tool calls of a claude stream, each paired with its result and the text of a result (no AI), shared by
`mcp_usage` and `brain_usage`."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from koi import streamfile


@dataclass
class Call:
    id: str
    use_event: dict  # the assistant event; `parent_tool_use_id` says which helper agent called
    use: dict  # the tool_use block: name and input
    result_event: dict | None = None
    result: dict | None = None  # the tool_result block; None until it arrived


def result_text(content) -> str:
    """The text of a tool result, as it is counted in tokens; image blocks have none."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(b.get("text") or "") if isinstance(b, dict) else str(b) for b in content)
    return "" if content is None else str(content)


def walk(path: Path) -> Iterator[Call]:
    """Yields a call when it is made (`result` is None) and the same object again once its result is there, in the
    order of the stream. Reads a packed transcript too; OSError when there is none or it cannot be read."""
    pending: dict[str, Call] = {}
    # split at "\n" only: a tool result may hold a raw U+2028, which `str.splitlines` would cut in two
    for line in streamfile.read_bytes(Path(path)).decode(errors="replace").split("\n"):
        try:
            ev = json.loads(line)
            content = ev["message"]["content"]
        except (ValueError, KeyError, TypeError):
            continue
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if ev.get("type") == "assistant" and b.get("type") == "tool_use":
                call = pending[str(b.get("id"))] = Call(str(b.get("id")), ev, b)
                yield call
            elif ev.get("type") == "user" and b.get("type") == "tool_result":
                call = pending.pop(str(b.get("tool_use_id")), None)
                if call:
                    call.result_event, call.result = ev, b
                    yield call
