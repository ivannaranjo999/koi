"""The roles koi knows, their default run limits and tools, and the default model routing (re-exported by config)."""

from __future__ import annotations

from dataclasses import dataclass, field

ROLES = ("planner", "builder", "programmer", "uiux", "reviewer", "tester", "resolver", "architect")


@dataclass
class RoleConfig:
    model: str = "auto"  # "auto" = pick by ticket complexity (see ModelsConfig); or a fixed model name
    max_parallel: int = 1
    max_turns: int = 60
    # a role of the project's own without `roles.<name>.tools`; no Edit: koi keeps commits of the build roles only
    tools: list[str] = field(default_factory=lambda: ["Read", "Glob", "Grep", "Write", "Bash"])


DEFAULT_ROLES: dict[str, RoleConfig] = {
    "planner": RoleConfig("auto", 1, 40, ["Read", "Glob", "Grep", "Write", "Bash(git log:*)", "Bash(git show:*)", "Bash(ls:*)"]),
    # the default workflow's one session from idea to checked branch
    "builder": RoleConfig("auto", 2, 60, ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    "programmer": RoleConfig("auto", 2, 30, ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    "uiux": RoleConfig("auto", 1, 30, ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    # no whole shell: read-only commands, plus the project's test command (role_shell.tools_for)
    "reviewer": RoleConfig("auto", 2, 25, ["Read", "Glob", "Grep", "Write", *(f"Bash({c}:*)" for c in (
        "git log", "git show", "git diff", "git status", "cat", "ls", "head", "tail", "wc", "grep", "echo"))]),
    "tester": RoleConfig("auto", 1, 15, ["Read", "Glob", "Grep", "Write", "Bash"]),
    # resolves merge conflicts in koi's merge workspace (auto-merge); see conflicts.py
    "resolver": RoleConfig("auto", 1, 30, ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    # the weekly architecture review: reads the whole code, files at most one cleanup ticket; see arch_review.py
    "architect": RoleConfig("auto", 1, 60, ["Read", "Glob", "Grep", "Write", "Bash(git log:*)", "Bash(git show:*)", "Bash(ls:*)"]),
}


def _default_routing() -> dict[str, dict[str, str]]:
    # role -> ticket complexity -> model tier. The cheap table: coding roles use medium even for large tickets;
    # failures step up (see ModelsConfig.escalate_after). `models.quality_bias` lifts cells on top (quality_bias.py).
    return {
        "planner": {"small": "medium", "medium": "medium", "large": "large"},
        "builder": {"small": "medium", "medium": "large", "large": "large"},
        "programmer": {"small": "small", "medium": "medium", "large": "medium"},
        "uiux": {"small": "small", "medium": "medium", "large": "medium"},
        "reviewer": {"small": "small", "medium": "medium", "large": "medium"},
        "tester": {"small": "small", "medium": "small", "large": "medium"},
        "resolver": {"small": "small", "medium": "small", "large": "small"},
        "architect": {"small": "large", "medium": "large", "large": "large"},
    }
