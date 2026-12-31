"""koi's help on one screen (`koi -h`): the verbs of the table, then the commands that stay alone."""
from __future__ import annotations

import argparse

from koi import __version__, licence
from koi.things import table

# The commands beside the verbs, in the order help shows them: (names of one row, what they do in the same order).
COMMANDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("status", "up", "down"), "What koi does and what needs you; start it; stop it"),
    (("idea", "approve", "answer"), "Give the team an idea; say OK; answer an agent"),
    (("pause", "resume", "retry"), "Pause koi or a ticket; go on; build a ticket again"),
    (("logs", "chat", "dash"), "What an agent did; talk to kAI; open the dashboard"),
    (("init", "doctor"), "Set up koi for a repository; check the setup"),
    (("update", "uninstall"), "Update koi; remove it from this machine"),
)


def command_names() -> list[str]:
    """The commands help shows (not the internal `smoke`)."""
    return [*table.verbs(), *(name for names, _ in COMMANDS for name in names)]


def commands_hint() -> str:
    """The verbs and the commands, one row each: the body of `koi -h`, also printed after an unknown command."""
    verbs = [(v, table.VERBS[v]) for v in table.verbs()]
    alone = [(", ".join(names), text) for names, text in COMMANDS]
    width = max(len(words) for words, _ in verbs + alone)
    rows = ["Verbs ('koi VERB -h' lists the things, 'koi VERB THING -h' the options):",
            *(f"  {words:<{width}}  {text}" for words, text in verbs),
            "",
            "Commands ('koi COMMAND -h' explains one):",
            *(f"  {words:<{width}}  {text}" for words, text in alone)]
    return "\n".join(rows) + "\n"


def top_help() -> str:
    """`koi -h`: at most 24 lines of 80 columns (tests/test_cli_help.py)."""
    return ("Usage:  koi VERB THING [NAME]  |  koi COMMAND  |  koi (the status)\n\n"
            + commands_hint()
            + "\nExamples:\n"
              "  koi get tickets  |  koi describe T-3  |  koi set T-3 priority=1\n"
              "Options:  -p NAME  the project (default: the one whose repo you are in)\n"
              "          --no-input  never ask     --version     -h, --help\n"
              f"{licence.SPDX}, source: {licence.source_url(__version__)}\n")


class _TopHelp(argparse.Action):
    """`koi -h`: this list instead of argparse's flat one."""

    def __call__(self, parser, namespace, values, option_string=None):
        print(top_help(), end="")
        parser.exit()
