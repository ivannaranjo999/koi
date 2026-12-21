"""Count MCP tool calls, errors and result size from a run's `out/stream.jsonl` (pure, no AI)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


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
    pending: dict[str, tuple[tuple[str, str], float | None]] = {}
    path = Path(path)
    if not path.is_file():
        return out
    with path.open(errors="replace") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            msg = ev.get("message") if isinstance(ev, dict) else None
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for b in content:
                if not isinstance(b, dict):
                    continue
                if ev.get("type") == "assistant" and b.get("type") == "tool_use":
                    key = split_name(str(b.get("name", "")))
                    if key:
                        out.setdefault(key, Counts()).calls += 1
                        pending[str(b.get("id"))] = (key, _ts(ev))
                elif ev.get("type") == "user" and b.get("type") == "tool_result":
                    hit = pending.pop(str(b.get("tool_use_id")), None)
                    if not hit:
                        continue
                    c, start, end = out[hit[0]], hit[1], _ts(ev)
                    c.errors += 1 if b.get("is_error") else 0
                    c.result_tokens += estimate_tokens(_text(b.get("content")))
                    if start is not None and end is not None:
                        c.duration_ms = (c.duration_ms or 0) + max(0, int((end - start) * 1000))
    return out
