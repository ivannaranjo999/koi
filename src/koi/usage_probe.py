"""The real usage numbers: one tiny request (a few tokens), whose answer carries the used share of both windows.

For when `/usage` cannot be trusted, see `live_usage.Readings`. Uses the machine's normal Claude login, like `/usage`."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from koi import live_usage, usage

ARGS = ["-p", "ok", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--no-session-persistence",
        "--tools", "", "--system-prompt", "Reply: ok", "--strict-mcp-config", "--setting-sources", ""]


def probe(claude_bin: str = "claude", timeout: int = 60) -> live_usage.LimitSignal | None:
    """None when the request fails without numbers (offline, not logged in)."""
    try:
        with tempfile.TemporaryDirectory(prefix="koi-usage-") as tmp:
            out = Path(tmp) / "out.jsonl"
            with out.open("wb") as f:
                subprocess.run([claude_bin, *ARGS], stdout=f, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               timeout=timeout, cwd=tmp, env=usage.usage_env())
            return live_usage.read_tail(out)
    except (OSError, subprocess.SubprocessError):
        return None
