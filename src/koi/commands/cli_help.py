"""koi's help layout: the grouped command list (`koi -h`)."""
from __future__ import annotations

import argparse

from koi.things import table

# The commands `koi -h` shows, in order, per section (name, one line); `sections` adds the verbs of the table.
SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Common commands", [
        ("status", "What koi is doing, why, and what needs you (the default)"),
        ("up", "Start koi and the dashboard (-d: in the background)"),
        ("down", "Stop koi; running work is kept"),
        ("chat", "Talk to kAI, the assistant for using koi"),
        ("idea", "Give the team an idea or a bug (--bug)"),
        ("logs", "What an agent did"),
        ("retry", "Send a ticket back to work"),
        ("pause", "Pause koi, or one ticket"),
        ("resume", "Resume koi, or one ticket"),
        ("approve", "Say yes to what waits for your OK"),
        ("answer", "Answer an agent, or say what to change"),
    ]),
    ("Management commands", [
        ("job", "Run a routine, a deploy or a data fetch now: run"),
        ("dash", "The dashboard, also on your phone (--lan)"),
    ]),
    ("System", [
        ("init", "Set up koi for a git repository"),
        ("doctor", "Check the setup and say what to fix"),
        ("update", "Update koi"),
        ("system", "service, image, tool, brain, ci-check, uninstall"),
    ]),
]


def sections() -> list[tuple[str, list[tuple[str, str]]]]:
    """SECTIONS with the verbs of the table after the common commands."""
    return [SECTIONS[0], ("Verbs (koi VERB THING [NAME]; koi VERB alone lists the things)",
                          [(v, table.VERBS[v]) for v in table.verbs()]), *SECTIONS[1:]]


def command_names() -> list[str]:
    """The commands help shows (not the internal `smoke`)."""
    return [name for _, rows in sections() for name, _ in rows]


def top_help() -> str:
    """`koi -h`: the grouped command list, like docker's."""
    width = max(map(len, command_names()))
    out = ["Usage:  koi [-p PROJECT] COMMAND [ARGS]", "", "A self-hosted software team of AI coding agents (Claude Code, Codex, ...).", ""]
    for title, rows in sections():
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
    width = max(map(len, command_names()))
    lines = ["commands:"]
    for _, rows in sections():
        lines += [f"  {name:<{width}}  {text}" for name, text in rows]
    lines.append("run `koi <command> -h` for details")
    return "\n".join(lines) + "\n"


class _TopHelp(argparse.Action):
    """`koi -h`: the grouped command list instead of argparse's flat one."""

    def __call__(self, parser, namespace, values, option_string=None):
        print(top_help(), end="")
        parser.exit()
