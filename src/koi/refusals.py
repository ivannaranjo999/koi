"""Tool calls an agent's tool refused because the role may not make them: how to tell, and what people read about it.

Nobody can approve anything inside a run, so the tool's own words ("This command requires approval") never reach a
person: they read as if koi waited for them. The agent gets the refusal as an answer and goes on."""

from __future__ import annotations

import re

_TAGS = re.compile(r"</?tool_use_error>")
# How the agent tools say it, from the start of the answer. Claude Code also marks each refusal with an event of its
# own (`koi.feed`), so a new wording there needs nothing here; this is for older transcripts and the other tools. The
# `Permission denied` of a program is an ordinary error, and so is one of these sentences inside a command's output.
_REFUSAL = re.compile(
    r"(?:Error: )?(?:"
    r"Claude requested permissions? to .{1,2000}?but you haven't granted it yet"
    r"|Permission to use .{1,2000}? has been denied"
    r"|Permission for this tool use was denied"
    r"|This (?:Bash )?command (?:requires approval|contains multiple operations.{0,200}? requires? approval)"
    r"|MCP tool call requires approval"
    r"|[^\n]{1,2000}? was blocked\. For security, Claude Code may only"
    r"|[^\n]{1,2000}? needs approval\. The path is inside the working directories"
    r"|Permission denied and could not request permission from user"  # Copilot CLI
    r"|Tool execution denied by policy"  # Gemini CLI
    r")", re.S)


def is_refusal(answer: str) -> bool:
    """Whether the failed answer of a call says that the tool did not run it."""
    return bool(_REFUSAL.match(_TAGS.sub("", answer).strip()))


def why(role: str = "", calls: int = 0) -> str:
    """The reason people read next to a refused call; with `calls` the warning about that many of them in one run."""
    return (f"{calls} tool calls not" if calls else "Not") + f" allowed for the {role or 'agent'}; it goes on another way"
