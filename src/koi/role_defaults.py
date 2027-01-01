"""The roles koi knows, their default tools and turns, and the default model routing."""

from __future__ import annotations

from dataclasses import dataclass, field

from koi import fixed_values

ROLES = ("builder", "uiux", "reviewer", "resolver", "architect")


@dataclass
class RoleConfig:
    model: str = "auto"  # "auto" = pick by ticket complexity (see ModelsConfig); or a fixed model name
    # a role of the project's own without `roles.<name>.tools`; no Edit: koi keeps commits of the build roles only
    tools: list[str] = field(default_factory=lambda: ["Read", "Glob", "Grep", "Write", "Bash"])


DEFAULT_ROLES: dict[str, RoleConfig] = {
    # the default workflow's one session from idea to checked branch
    "builder": RoleConfig("auto", ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    "uiux": RoleConfig("auto", ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    # no whole shell: read-only commands, plus the project's test command (role_shell.tools_for)
    "reviewer": RoleConfig("auto", ["Read", "Glob", "Grep", "Write", *(f"Bash({c}:*)" for c in (
        "git log", "git show", "git diff", "git status", "cat", "ls", "head", "tail", "wc", "grep", "echo"))]),
    # resolves merge conflicts in koi's merge workspace (auto-merge); see conflicts.py
    "resolver": RoleConfig("auto", ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    # the weekly architecture review: reads the whole code, files at most one cleanup ticket; see arch_review.py
    "architect": RoleConfig("auto", ["Read", "Glob", "Grep", "Write", "Bash(git log:*)", "Bash(git show:*)", "Bash(ls:*)"]),
}


def turns(role: str) -> int:
    """The role's built-in turns per run: the floor of the learned cap (`modelstats.turn_cap`)."""
    return fixed_values.ROLE_TURNS.get(role, fixed_values.OWN_ROLE_TURNS)


def _default_routing() -> dict[str, dict[str, str]]:
    # role -> ticket complexity -> model tier. The cheap table: builder and uiux use medium even for large tickets;
    # failures step up (see fixed_values.ESCALATE_AFTER). `models.quality_bias` lifts cells on top (quality_bias.py).
    return {
        "builder": {"small": "medium", "medium": "medium", "large": "medium"},
        "uiux": {"small": "small", "medium": "medium", "large": "medium"},
        "reviewer": {"small": "small", "medium": "medium", "large": "medium"},
        "resolver": {"small": "small", "medium": "small", "large": "small"},
        "architect": {"small": "large", "medium": "large", "large": "large"},
    }
