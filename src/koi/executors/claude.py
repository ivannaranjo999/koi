"""Claude Code (headless, stream-json) as an executor."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from koi.executors import Needs, Usage, parse_stream_json, register

# Commits are authored by plain "koi" (no Co-Authored-By trailer). Empty attribution hides the trailer in
# current Claude Code; includeCoAuthoredBy covers older versions. Passed as a flag so it applies in both runners.
NO_ATTRIBUTION_SETTINGS = json.dumps(
    {"attribution": {"commit": "", "pr": ""}, "includeCoAuthoredBy": False}, separators=(",", ":"))


class ClaudeExecutor:
    name = "claude"
    stage_only = False
    needs = Needs(binary="claude", env=("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"), billing="subscription")

    def script(self, spec, root: str) -> str:
        q = shlex.quote
        args = [
            "claude", "-p",
            "--model", spec.model,
            "--max-turns", str(spec.max_turns),
            "--output-format", "stream-json", "--verbose",
            "--append-system-prompt-file", f"{root}/ctx/system.md",
            "--exclude-dynamic-system-prompt-sections",
            "--strict-mcp-config",
            "--setting-sources", "project",  # only the repo's own .claude/ settings, never the user's
            "--settings", NO_ATTRIBUTION_SETTINGS,  # before --allowedTools (variadic)
            "--allowedTools", *spec.tools,
        ]
        if spec.max_budget_usd is not None:
            args += ["--max-budget-usd", f"{spec.max_budget_usd:.2f}"]
        cmd = " ".join(q(a) for a in args)
        return f"{cmd} < {q(root + '/ctx/prompt.md')} > {q(root + '/out/stream.jsonl')} 2> {q(root + '/out/stderr.log')}\n"

    def finish(self, spec) -> None:
        return None

    def parse_usage(self, workdir: Path) -> Usage | None:
        return parse_stream_json(workdir / "out" / "stream.jsonl")


register(ClaudeExecutor())
