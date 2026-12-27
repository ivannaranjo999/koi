"""Shell commands of roles that do not get the whole shell (reviewer, architect): the allow rules and the prompt text.

A role with plain `Bash` may run anything. A role with only `Bash(<command>:*)` rules gets every other command
refused, and each refusal costs a turn, so its prompt lists what it may run."""

from __future__ import annotations

import re
from collections.abc import Sequence

from koi.role_defaults import DEFAULT_ROLES

_RULE = re.compile(r"Bash\((.+?)(?::\*)?\)")
_ENV = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s\"']*)\s+)+")


def verify_rules(verify: str | None) -> list[str]:
    """Allow rules for the project's own verify command: one per command of an `a && b` line, extra arguments
    allowed (one test file). A part with shell syntax a rule cannot express is left out."""
    rules: list[str] = []
    for part in re.split(r"&&|\|\||;|\n", verify or ""):
        part = part.strip()
        if not part or re.search(r"[|<>()`$&:*]", part) or part.split()[0] in ("cd", "export", "set"):
            continue
        for cmd in (part, _ENV.sub("", part)):
            rule = f"Bash({cmd}:*)"
            if cmd and rule not in rules:
                rules.append(rule)
    return rules


def tools_for(role: str, configured: Sequence[str], stage_tools: Sequence[str] | None, verify: str | None) -> list[str]:
    """The run's tools. The reviewer's default list also gets the project's test command; a list the user wrote
    (for the role or the stage) is used exactly as written."""
    if stage_tools is not None:
        return list(stage_tools)
    tools = list(configured)
    if role == "reviewer" and tools == DEFAULT_ROLES["reviewer"].tools:
        tools += [r for r in verify_rules(verify) if r not in tools]
    return tools


def allowed_commands(tools: Sequence[str]) -> list[str] | None:
    """The commands a run may start, or None when nothing needs saying (whole shell, or no shell rules)."""
    if "Bash" in tools:
        return None
    return [m.group(1) for t in tools if (m := _RULE.fullmatch(t))] or None


def prompt_line(commands: Sequence[str]) -> str:
    return ("Shell commands you may run (with any arguments): " + ", ".join(f"`{c}`" for c in commands) + ". Every "
            "other command is refused and costs a turn: no `cd`, loops, variables or redirects. Use Read, Glob and "
            "Grep for files.")
