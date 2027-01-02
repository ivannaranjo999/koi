"""Count MCP tool calls, errors and result size from a run's `out/stream.jsonl` (no AI)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from koi import stream_calls


@dataclass
class Counts:
    calls: int = 0
    errors: int = 0
    result_tokens: int = 0
    duration_ms: int | None = None


def estimate_tokens(text: str) -> int:
    """Rough token count: characters / 4, rounded up."""
    return -(-len(text) // 4)


def split_name(name: str) -> tuple[str, str] | None:
    """`mcp__<server>__<tool>` -> (server, tool); the tool part may itself contain `__`."""
    if not name.startswith("mcp__"):
        return None
    server, sep, tool = name[5:].partition("__")
    return (server, tool) if server and sep and tool else None


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return "" if content is None else str(content)


def _ts(ev: dict) -> float | None:
    v = ev.get("timestamp")
    try:
        return float(v) if isinstance(v, (int, float)) else datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def parse_calls(path: Path) -> dict[tuple[str, str], Counts]:
    out: dict[tuple[str, str], Counts] = {}
    try:
        for call in stream_calls.walk(path):
            key = split_name(str(call.use.get("name", "")))
            if not key:
                continue
            if call.result is None:
                out.setdefault(key, Counts()).calls += 1
                continue
            c, start, end = out[key], _ts(call.use_event), _ts(call.result_event)
            c.errors += 1 if call.result.get("is_error") else 0
            c.result_tokens += estimate_tokens(_text(call.result.get("content")))
            if start is not None and end is not None:
                c.duration_ms = (c.duration_ms or 0) + max(0, int((end - start) * 1000))
    except FileNotFoundError:
        pass
    return out
