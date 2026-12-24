"""GitHub Copilot CLI (`copilot --output-format json`, npm `@github/copilot`) as an executor.

Like Codex it has no system-prompt flag, so the role prompt goes in front of the user prompt, on stdin: `-p TEXT` would
exceed the size limit of one argument. A run logs in with `COPILOT_GITHUB_TOKEN` only (see `credentials.py`). There is no
`mcp` attribute, so the engine refuses a stage with `mcp:`.

The flags and event names koi relies on are all in this file and in `koi/feed_copilot.py`. They were written without the
CLI at hand; the parser therefore skips what it does not know, and anything short of a clean `result` is an error."""

from __future__ import annotations

import json
from pathlib import Path

from koi.executors import Needs, Usage, register
from koi.executors.codex import CLAUDE_ALIASES, prompts_on_stdin, unnamed

# no question to a person, no self-update; file access stays limited to repo/ and the folders of --add-dir
FLAGS = ("--output-format", "json", "--allow-all-tools", "--no-ask-user", "--no-auto-update")


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


class CopilotExecutor:
    name = "copilot"
    stage_only = False
    needs = Needs(binary="copilot", env=("COPILOT_GITHUB_TOKEN",), billing="subscription")

    def model_args(self, spec) -> list[str]:
        """Every written name is passed: Copilot serves Claude models too, as `claude-...`. Only Claude Code's bare
        aliases mean nothing to it."""
        model = spec.model or ""
        return [] if unnamed(model) or model in CLAUDE_ALIASES else ["--model", model]

    def script(self, spec, root: str) -> str:
        return prompts_on_stdin(["copilot", *FLAGS, "--add-dir", f"{root}/out", "--add-dir", f"{root}/ctx",
                                 *self.model_args(spec)], root)

    def finish(self, spec) -> None:
        return None

    def parse_usage(self, workdir: Path) -> Usage | None:
        """Success only with a final `result` whose `exitCode` is 0. Tokens the CLI does not report stay 0, and so does
        the cost: a subscription has no price per run."""
        usage = Usage()
        try:
            lines = (workdir / "out" / "stream.jsonl").read_text(errors="replace").splitlines()
        except OSError:
            return usage
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind, data = ev.get("type"), ev.get("data") if isinstance(ev.get("data"), dict) else {}
            if kind == "assistant.message":
                usage.output_tokens += _count(data.get("outputTokens"))
                if data.get("parentToolCallId"):
                    continue  # a helper agent's words
                usage.num_turns += 1
                if data.get("content"):
                    usage.text = str(data["content"])
            elif kind == "session.error":
                usage.api_error, usage.subtype = str(data.get("message") or "error")[:500], "error"
            elif kind == "result":
                code = ev.get("exitCode")
                usage.session_id = str(ev["sessionId"]) if ev.get("sessionId") else None
                usage.is_error = isinstance(code, bool) or code != 0
                usage.subtype = "error" if usage.is_error else "success"
        if not usage.is_error:
            usage.api_error = None  # an error the CLI recovered from
        elif usage.api_error:
            usage.text = usage.api_error  # the engine reads a usage limit or a missing login from the text
        return usage


register(CopilotExecutor())
