"""Claude Code (headless, stream-json) as an executor."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from koi.executors import Needs, Usage, parse_stream_json, register

# Commits are authored by plain "koi" (no Co-Authored-By trailer). Empty attribution hides the trailer in
# current Claude Code; includeCoAuthoredBy covers older versions. Passed as a flag so it applies in both runners.
# showThinkingSummaries: without it `claude -p` streams thinking blocks with an empty text (T-394). A setting, not the
# hidden --thinking-display flag, because an older CLI ignores a setting it does not know but stops at an unknown flag.
RUN_SETTINGS = json.dumps(
    {"attribution": {"commit": "", "pr": ""}, "includeCoAuthoredBy": False, "showThinkingSummaries": True}, separators=(",", ":"))


class ClaudeExecutor:
    name = "claude"
    stage_only = False
    mcp = True  # can be given MCP servers (spec.mcp)
    effort = True  # has thinking effort levels (spec.effort)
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
            "--add-dir", f"{root}/ctx", f"{root}/out", *(f"{root}/{d}" for d in spec.read_dirs),  # else reading the ticket or writing the result is refused
            "--settings", RUN_SETTINGS,  # before --allowedTools (variadic)
        ]
        if spec.effort:
            args += ["--effort", spec.effort]
        tools = list(spec.tools)
        if spec.mcp:  # only the stage's servers (--strict-mcp-config above ignores every other source)
            args += ["--mcp-config", f"{root}/ctx/mcp.json"]
            rules = spec.mcp_rules or {}
            tools += rules.get("allow") or []
            if rules.get("deny"):
                args += ["--disallowedTools", *rules["deny"]]
        args += ["--allowedTools", *tools]
        if spec.max_budget_usd is not None:
            args += ["--max-budget-usd", f"{spec.max_budget_usd:.2f}"]
        cmd = " ".join(q(a) for a in args)
        return f"{cmd} < {q(root + '/ctx/prompt.md')} > {q(root + '/out/stream.jsonl')} 2> {q(root + '/out/stderr.log')}\n"

    def finish(self, spec) -> None:
        return None

    def parse_usage(self, workdir: Path) -> Usage | None:
        return parse_stream_json(workdir / "out" / "stream.jsonl")


register(ClaudeExecutor())
