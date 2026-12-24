"""koi's help layout: the grouped command list (`koi -h`), the older names that still work, and the
verb aliases (list -> ls, remove -> rm) every noun group accepts."""
from __future__ import annotations

import argparse

# Verb aliases accepted by every noun group: the long word -> the verb help shows.
VERB_ALIASES = {"list": "ls", "remove": "rm", "delete": "rm"}

# The commands `koi -h` shows, in order, per section (name, one line).
SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Common commands", [
        ("status", "What koi is doing, why, and what needs you (the default)"),
        ("up", "Start koi and the dashboard (-d: in the background)"),
        ("down", "Stop koi; running work is kept"),
        ("chat", "Talk to kAI, the assistant for using koi"),
        ("idea", "Give the team an idea or a bug (--bug)"),
        ("ls", "List tickets and what each one waits for"),
        ("show", "A ticket: where it is and what it needs (--full: everything)"),
        ("why", "Why a ticket waits, or why koi runs fewer agents (why usage)"),
        ("logs", "An agent run's transcript (--list: recent runs)"),
        ("edit", "Change a ticket: priority, kind, title or status"),
        ("retry", "Send a ticket back to work"),
        ("pause", "Pause koi, or one ticket"),
        ("resume", "Resume koi, or one ticket"),
        ("drop", "Say that a ticket will not be done (undrop: take it back)"),
        ("todo", "What agents asked you: things to do (done) and questions (answer)"),
    ]),
    ("Management commands", [
        ("project", "Projects: ls, new, add"),
        ("config", "Settings: get, set, unset, ls, edit, path"),
        ("workflow", "The pipeline stages: show, set, edit, preset"),
        ("role", "Agent prompts: ls, show, set, edit, diff, reset"),
        ("rule", "House rules every change must follow: ls, add, edit, rm"),
        ("mcp", "MCP servers: ls, add, edit, rm, enable, disable, assign, import, test, status, usage"),
        ("skill", "Skills: ls, add, rm, assign"),
        ("job", "Routines (housekeeping, architecture review): ls, show, run"),
        ("dash", "The dashboard and phone access: pair, devices, revoke"),
    ]),
    ("Reports", [
        ("usage", "Your Claude subscription usage (free)"),
        ("cost", "Spend per role, ticket and run (--overhead: multi-agent overhead)"),
        ("models", "Which model koi picks per role, and why"),
        ("digest", "What happened and what comes next"),
    ]),
    ("System", [
        ("init", "Set up koi for a git repository"),
        ("release", "Release the work branch now"),
        ("doctor", "Check the setup and say what to fix"),
        ("update", "Update koi"),
        ("system", "service, image, tool, brain, issues, ci-check, uninstall"),
    ]),
]

# Older command names that still work (hidden from help) -> the current way to say it.
COMMAND_ALIASES = {
    "goal": "idea", "new": "idea --ready", "queue": "ls", "done": "edit ID --status done",
    "move": "edit ID --status S", "actions": "todo", "jobs": "job", "skills": "skill",
    "service": "system service", "image": "system image", "brain": "system brain", "issues": "system issues",
    "uninstall": "system uninstall", "ci-check": "system ci-check",
}


class _Choices(tuple):
    """Choices that help lists (the current verbs) plus hidden aliases that are still accepted."""

    def __new__(cls, shown, hidden=()):
        obj = super().__new__(cls, shown)
        obj.hidden = frozenset(hidden)
        return obj

    def __contains__(self, item) -> bool:
        return tuple.__contains__(self, item) or item in self.hidden


def _verbs(shown: list[str], handler_names: dict[str, str] | None = None) -> _Choices:
    """`shown` verbs plus their long aliases (list, remove, delete) when the short one is shown."""
    hidden = [k for k, v in VERB_ALIASES.items() if v in shown]
    hidden += [v for v in (handler_names or {}).values() if v not in shown]
    return _Choices(shown, hidden)


def _with_verbs(fn, to_handler: dict[str, str], field: str = "action"):
    """Wrap a handler written for long verbs (list, remove): map the verb the user typed to the handler's."""
    def run(args):
        v = getattr(args, field, None)
        v = VERB_ALIASES.get(v, v)
        setattr(args, field, to_handler.get(v, v))
        return fn(args)
    run.__wrapped__ = fn
    return run


def top_help() -> str:
    """`koi -h`: the grouped command list, like docker's."""
    width = max(len(n) for _, rows in SECTIONS for n, _ in rows)
    out = ["Usage:  koi [-p PROJECT] COMMAND [ARGS]", "", "A self-hosted software team of AI coding agents (Claude Code, Codex, ...).", ""]
    for title, rows in SECTIONS:
        out.append(f"{title}:")
        out += [f"  {name:<{width}}  {text}" for name, text in rows]
        out.append("")
    out += ["Global options:",
            "  -p, --project NAME  the project (default: the one whose repo you are in)",
            "  --no-input          never ask questions; a missing argument is an error",
            "  --version           print the version",
            "  -h, --help          this help",
            "",
            "Ticket ids can be written T-143, t143 or 143.",
            "Run 'koi COMMAND -h' for more on a command. 'koi' alone shows the status."]
    return "\n".join(out) + "\n"


def commands_hint() -> str:
    """The short command list printed after an unknown command."""
    width = max(len(n) for _, rows in SECTIONS for n, _ in rows)
    lines = ["commands:"]
    for _, rows in SECTIONS:
        lines += [f"  {name:<{width}}  {text}" for name, text in rows]
    lines.append("run `koi <command> -h` for details")
    return "\n".join(lines) + "\n"


class _TopHelp(argparse.Action):
    """`koi -h`: the grouped command list instead of argparse's flat one."""

    def __call__(self, parser, namespace, values, option_string=None):
        print(top_help(), end="")
        parser.exit()
