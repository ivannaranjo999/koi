"""Executors: the tool a run uses (Claude Code, Codex, Copilot, Gemini or local-ai). The runner only knows how to start `ctx/run.sh`;
the executor builds the command inside it and reads the run's usage afterwards."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from koi.live_usage import LimitSignal, from_event

if TYPE_CHECKING:
    from koi.runners import RunSpec

DEFAULT = "claude"


class UnknownExecutorError(ValueError):
    """A tool name no executor is registered under (a stage or project `tool:` the engine cannot run)."""


class McpUnsupportedError(ValueError):
    """A stage with `mcp:` servers runs on a tool that cannot be given MCP servers."""


@dataclass(frozen=True)
class Needs:
    binary: str
    env: tuple[str, ...] = ()
    billing: str = "subscription"  # subscription | api | none


@dataclass
class Usage:
    """What a run cost, read from its output after it exited."""
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    num_turns: int = 0
    session_id: str | None = None
    is_error: bool = True
    subtype: str = "no_result"
    text: str = ""
    api_error: str | None = None
    api_status: int | None = None  # HTTP status of the request the run ended on (claude only)
    limit: LimitSignal | None = None  # the last usage reading in the output (claude only)
    limit_hit: bool = False  # the run ended because a usage limit was reached


def count(value: object) -> int:
    """A token count as a tool reported it, 0 when it is missing or no number."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def settle_error(usage: Usage, limit_words: re.Pattern[str] | None = None) -> None:
    """Decide what the errors seen in a stream mean, once its end is known. `limit_words` finds a usage limit in the
    error text of a tool whose wording the engine does not know."""
    if not usage.is_error:
        usage.api_error = None  # an error the CLI recovered from
    elif usage.api_error:
        usage.text = usage.api_error  # the engine reads a usage limit or a missing login from the text
        usage.limit_hit = bool(limit_words and limit_words.search(usage.api_error))


class Executor(Protocol):
    name: str
    needs: Needs
    stage_only: bool  # True: only a workflow stage can pick it, not the project `tool`

    def script(self, spec: RunSpec, root: str) -> str:
        """The command line of `ctx/run.sh`: reads ctx/prompt.md, writes out/stream.jsonl and out/stderr.log."""
        ...

    def finish(self, spec: RunSpec) -> None:
        """Optional hook the engine calls after the run exited."""
        ...

    def parse_usage(self, workdir: Path) -> Usage | None: ...


_REGISTRY: dict[str, Executor] = {}


def register(executor: Executor) -> None:
    _REGISTRY[executor.name] = executor


def _load_builtin() -> None:
    from koi.executors import claude, codex, command, copilot, gemini, local_ai  # noqa: F401  (register themselves)


def names() -> list[str]:
    _load_builtin()
    return sorted(_REGISTRY)


def project_names() -> list[str]:
    """Names a project's `tool:` may take (executors that run a whole stage, like `command`, are left out)."""
    _load_builtin()
    return sorted(n for n, e in _REGISTRY.items() if not getattr(e, "stage_only", False))


def get(name: str | None) -> Executor:
    _load_builtin()
    key = name or DEFAULT  # NULL in the database means claude
    try:
        return _REGISTRY[key]
    except KeyError:
        raise UnknownExecutorError(
            f"unknown executor {key!r}; known executors: {', '.join(sorted(_REGISTRY))}") from None


def parse_stream_json(path: Path) -> Usage:
    """Fold a Claude Code stream-json file into Usage (no_result/is_error when there is no result event)."""
    usage = Usage()
    if not path.exists():
        return usage
    for line in path.read_text(errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("session_id"):
            usage.session_id = event["session_id"]
        usage.limit = from_event(event) or usage.limit
        if event.get("type") == "result":
            u = event.get("usage") or {}
            usage.cost_usd = float(event.get("total_cost_usd") or 0)
            usage.input_tokens = int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
            usage.output_tokens = int(u.get("output_tokens") or 0)
            usage.cache_read_tokens = int(u.get("cache_read_input_tokens") or 0)
            usage.num_turns = int(event.get("num_turns") or 0)
            usage.is_error = bool(event.get("is_error"))
            usage.subtype = str(event.get("subtype") or "")
            usage.text = str(event.get("result") or "")
            usage.api_error = event.get("api_error")
            usage.api_status = count(event.get("api_error_status")) or None
            usage.limit_hit = usage.is_error and (usage.api_status == 429
                                                  or bool(usage.limit and usage.limit.rejected))
    return usage
