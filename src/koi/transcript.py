"""Turn a run's stream.jsonl into a short readable transcript (the agent's "chat").

One line per event, a fixed-width kind first: init, think, say, tool, error, result (plain ASCII, T-383)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from koi import streamfile


def _short(value, limit: int = 200) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _clean(value: Any, clean: Callable[[str], str]) -> Any:
    """`clean` applied to every text inside an event."""
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return [_clean(v, clean) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v, clean) for k, v in value.items()}
    return value


def render(path: Path, thoughts: bool = True, full: bool = False, clean: Callable[[str], str] | None = None) -> str:
    """`thoughts=False` leaves out the think lines, `full` prints them uncut. `clean` hides secrets: it gets each text
    before it is shortened (a cut secret is no longer found) and the finished lines (a secret under a JSON key)."""
    try:
        raw_lines = streamfile.lines(path)
    except OSError:
        return streamfile.missing(path)
    lines: list[str] = []
    for raw in raw_lines:
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if clean:
            ev = _clean(ev, clean)
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            lines.append(f"init    session {ev.get('session_id')}, model {ev.get('model')}")
        elif kind == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                if block.get("type") == "text" and block.get("text", "").strip():
                    lines.append(f"say     {_short(block['text'], 600)}")
                elif block.get("type") == "thinking" and thoughts and (text := str(block.get("thinking") or "").strip()):
                    lines.append(f"think   {_short(text, len(text) if full else 600)}")
                elif block.get("type") == "tool_use":
                    lines.append(f"tool    {block.get('name')} {_short(block.get('input'), 160)}")
        elif kind == "user":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("is_error"):
                    lines.append(f"error   {_short(block.get('content'), 160)}")
        elif kind == "result":
            lines.append(f"result  {ev.get('subtype')}, {ev.get('num_turns')} turns, ${ev.get('total_cost_usd') or 0:.3f}: "
                         f"{_short(ev.get('result') or '', 300)}")
    text = "\n".join(lines) or "empty transcript"
    return clean(text) if clean else text
