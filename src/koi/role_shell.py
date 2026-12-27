"""Shell commands of roles that do not get the whole shell (reviewer, architect): the allow rules and the prompt text.

A role with plain `Bash` may run anything. A role with only `Bash(<command>:*)` rules gets every other command
refused, and each refusal costs a turn, so its prompt lists what it may run.

How Claude Code reads a rule (checked with `scripts/shell_rules_check.py`, which asks the real CLI): `Bash(git log:*)`
is a prefix, a line joined with `;`, `|` or `&&` needs a rule for each part, and a redirect needs an `Edit(...)` rule for
the file. `Edit(<folder>/**)` covers the Write tool too, while a plain `Write` allows every file.
By itself it allows commands that only read (`git grep`, `sort`, `diff`, `sed -n`, `ls`), without the options that write
or start a program, and it looks past a `timeout N` in front, but not past a variable before that.

Left out on purpose:
- `git grep`: the CLI allows it by itself, and a rule would also allow `git grep -O<program>`, so it has none with `-C`.
- `awk`, `sed`, `sort`: a rule would allow the forms that write files or start programs. Read and Grep do that job.
- `sh -n FILE`: a rule for `sh -n` also allows `sh -n +n -c '<anything>'`, which runs it.
- `mkdir`: the Write tool makes the folder."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

from koi import verify_env
from koi.role_defaults import DEFAULT_ROLES

_RULE = re.compile(r"Bash\((.+?)(?::\*)?\)")
# Seconds agents give `timeout`. A list, because a rule cannot say "any number" without also allowing any command.
TIMEOUTS = (30, 60, 90, 100, 120, 150, 180, 200, 240, 280, 300, 360, 400, 420, 450, 480, 500, 540, 550, 560, 570, 580, 590,
            600, 900, 1200, 1800, 3600)
_PLAIN_PATH = re.compile(r"/[\w./@+-]*\w")  # no character with a meaning in a rule or in the shell
_TIMEOUT = re.compile(r"\btimeout \d+ ")
_GIT_C = re.compile(r"^git -C \S+ ")
_ENV = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|[^\s\"']*)\s+)+")


def verify_rules(verify: str | None) -> list[str]:
    """Allow rules for the project's own verify command: one per command of an `a && b` line, extra arguments
    allowed (one test file). A part with shell syntax a rule cannot express is left out."""
    rules: list[str] = []
    for part in re.split(r"&&|\|\||;|\n", verify or ""):
        part = part.strip()
        if not part or re.search(r"[|<>()`$&:*]", part) or part.split()[0] in ("cd", "export", "set"):
            continue
        for cmd in (part, verify_env.without(part)):
            rule = f"Bash({cmd}:*)"
            if cmd and rule not in rules:
                rules.append(rule)
        if env := _ENV.match(part):  # `X=1 timeout 600 <command>`
            rules += [f"Bash({env[0]}timeout {n} {part[env.end():]}:*)" for n in TIMEOUTS]
    return rules


def folder_rules(tools: Sequence[str], root: str | None) -> list[str]:
    """Rules that name the run's own folders: the git commands of `tools` with `git -C <root>/repo`, and changing files
    in `out/` with the Edit or Write tool or a redirect. For a folder behind a symlink (a moved `~/.koi`) also with its
    real path: the CLI wants a rule for both. None when a path could mean something else inside a rule."""
    roots = list(dict.fromkeys((root, os.path.realpath(root)))) if root else []
    if not roots or not all(_PLAIN_PATH.fullmatch(r) for r in roots):
        return []
    git = [c.removeprefix("git ") for c in allowed_commands(tools) or [] if c.startswith("git ")]
    return [rule for r in roots for rule in (  # `//` = from the root of the disk
        *(f"Bash(git -C {r}/repo {c}:*)" for c in git), f"Edit(/{r}/out/**)")]


def tools_for(role: str, configured: Sequence[str], stage_tools: Sequence[str] | None, verify: str | None,
              root: str | None = None) -> list[str]:
    """The run's tools. A default list without the whole shell also gets `git ls-files` and the rules for the run's
    folders below `root`, the reviewer's the project's test command too; a list the user wrote (for the role or the
    stage) is used exactly as written. The rule for `out/` replaces the plain `Write`, which would allow every file, the
    repository's too; `Write` stays only when `root` cannot be written as a rule, or the run could not leave its result."""
    if stage_tools is not None:
        return list(stage_tools)
    tools = list(configured)
    default = DEFAULT_ROLES.get(role)
    if default is None or tools != default.tools or "Bash" in tools:
        return tools
    tools.append("Bash(git ls-files:*)")
    folders = folder_rules(tools, root)
    if folders:
        tools.remove("Write")
    more = folders + (verify_rules(verify) if role == "reviewer" else [])
    return tools + [r for r in more if r not in tools]


def allowed_commands(tools: Sequence[str]) -> list[str] | None:
    """The commands a run may start, or None when nothing needs saying (whole shell, or no shell rules). A command
    with `timeout N` or `git -C` in it is left out when the plain one is there."""
    if "Bash" in tools:
        return None
    commands = [m.group(1) for t in tools if (m := _RULE.fullmatch(t))]
    known = set(commands)
    return [c for c in commands if (plain := _GIT_C.sub("git ", _TIMEOUT.sub("", c))) == c or plain not in known] or None


def prompt_line(commands: Sequence[str]) -> str:
    return ("Shell commands you may run (with any arguments): " + ", ".join(f"`{c}`" for c in commands) + ". Every "
            "other command is refused and costs a turn: no loops, variables or redirects. You are already in the "
            "repository: no `cd`, no `git -C`. Write files with the Write tool, handoff.md too; read and search with "
            "Read, Glob and Grep.")
