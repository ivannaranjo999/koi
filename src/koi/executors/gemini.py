"""Google's Gemini CLI (`gemini --output-format stream-json`, npm `@google/gemini-cli`) as an executor.

Like Codex it has no system-prompt flag, so the role prompt goes in front of the user prompt, on stdin; without a
terminal the CLI runs headless. A run logs in with `GEMINI_API_KEY`, or with the host's Google login file (see
`credentials.py`). There is no `mcp` attribute, so the engine refuses a stage with `mcp:`.

The flags, variables and event names koi relies on are all in this file and in `koi/feed_gemini.py`. They were written
without the CLI at hand; the parser therefore skips what it does not know, and anything short of a `result` with the
status `success` is an error."""

from __future__ import annotations

import json
import re
from pathlib import Path

from koi.executors import Needs, Usage, register
from koi.executors.codex import is_claude_name, prompts_on_stdin, unnamed
from koi.executors.copilot import _count

# yolo: no question to a person. The CLI's file tools stay in repo/ and the included folders, its shell tool does not
FLAGS = ("--output-format", "stream-json", "--approval-mode", "yolo")
# the run's repo/ is new to the CLI, which may refuse yolo in a folder it does not trust; the agent container is the
# boundary, so the CLI starts no sandbox of its own
SETTINGS = "GEMINI_CLI_TRUST_WORKSPACE=true GEMINI_SANDBOX=false"
# the key wins; without one the CLI must be told to use the login file. Tests the variable, never prints it
LOGIN = ('if [ -z "${GEMINI_API_KEY:-}" ] && [ -f "$HOME/.gemini/oauth_creds.json" ]; then '
         'export GOOGLE_GENAI_USE_GCA=true; fi\n')
_LIMIT = re.compile(r"quota|resource.?exhausted", re.I)  # Google's words for a usage limit


def _message(error: object) -> str:
    return str((error.get("message") if isinstance(error, dict) else error) or "")


class GeminiExecutor:
    name = "gemini"
    stage_only = False
    needs = Needs(binary="gemini", env=("GEMINI_API_KEY",), billing="api")

    def model_args(self, spec) -> list[str]:
        """No `--model` when koi has no name for this run, or only a Claude one."""
        model = spec.model or ""
        return [] if unnamed(model) or is_claude_name(model) else ["--model", model]

    def script(self, spec, root: str) -> str:
        args = ["gemini", *FLAGS, "--include-directories", f"{root}/out,{root}/ctx", *self.model_args(spec)]
        return f"{LOGIN}{SETTINGS} {prompts_on_stdin(args, root)}"

    def finish(self, spec) -> None:
        return None

    def parse_usage(self, workdir: Path) -> Usage | None:
        """Success only when the last `result` says so. `input_tokens` includes the cached ones, as with Codex. The CLI
        reports no cost and koi keeps no price list, so the cost stays 0."""
        usage = Usage()
        try:
            lines = (workdir / "out" / "stream.jsonl").read_text(errors="replace").splitlines()
        except OSError:
            return usage
        open_message = False  # the next delta continues the assistant's message
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = ev.get("type")
            if kind == "message" and ev.get("role") == "assistant":
                text = ev["content"] if isinstance(ev.get("content"), str) else ""
                delta = bool(ev.get("delta"))
                if open_message and delta:
                    usage.text += text
                else:
                    usage.text = text
                    usage.num_turns += 1
                open_message = delta
                continue
            if kind == "init":
                usage.session_id = str(ev["session_id"]) if ev.get("session_id") else None
            elif kind == "error":
                usage.api_error = _message(ev)[:500] or usage.api_error
            elif kind == "result":
                stats = ev.get("stats") if isinstance(ev.get("stats"), dict) else {}
                usage.input_tokens = _count(stats.get("input_tokens"))
                usage.output_tokens = _count(stats.get("output_tokens"))
                usage.cache_read_tokens = _count(stats.get("cached"))
                usage.is_error = ev.get("status") != "success"
                usage.subtype = "error" if usage.is_error else "success"
                usage.api_error = _message(ev.get("error"))[:500] or usage.api_error
            if kind in ("message", "tool_use", "tool_result", "result"):
                open_message = False
        if not usage.is_error:
            usage.api_error = None  # an error the CLI recovered from
        elif usage.api_error:
            usage.text = usage.api_error  # the engine reads a usage limit or a missing login from the text
            usage.limit_hit = bool(_LIMIT.search(usage.api_error))
        return usage


register(GeminiExecutor())
