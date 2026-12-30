"""The koi argument parser.

A short list of common commands on top, then `koi VERB THING [NAME]` from the verb table (`koi.things`), then `job`
and `dash`, then system commands.
`koi` alone shows the status.
The shared argument sets live in `argsets`, the help text in `cli_help`.
"""
from __future__ import annotations

import argparse
from koi import __version__
from koi import cli
from koi.commands import answer_cmd, chat_cmd, daemon, maintenance, tickets
from koi.commands.cli_help import _TopHelp
from koi.things import parse, work
from koi.commands.argsets import (
    _args_brain,
    _args_ci_check,
    _args_approve,
    _args_doctor,
    _args_image,
    _args_init,
    _args_jobs,
    _args_service,
    _args_logs, _args_status, _args_system_tool,
    _args_uninstall,
    _BRAIN_DESC,
    _CI_DESC,
    _SERVICE_DESC, _TOOL_DESC, _UNINSTALL_DESC,
)


def _hint_for(msg: str) -> str:
    """A next step for a runtime error we know about (empty when we don't)."""
    if msg.startswith("no ticket "):
        return "Try `koi get tickets -a` to list the ticket ids."
    return ""


def _build_parser() -> argparse.ArgumentParser:
    p = cli._KoiParser(prog="koi", description="A self-hosted software team of AI coding agents (Claude Code, Codex, ...).",
                       usage="koi [-p PROJECT] COMMAND [ARGS]", add_help=False)
    p.add_argument("-h", "--help", action=_TopHelp, nargs=0, help=argparse.SUPPRESS)
    p.add_argument("-p", "--project", help="project name (default: the one whose repo you are in)")
    p.add_argument("--no-input", action="store_true",
                   help="never ask questions, even in a terminal: a missing argument is an error")
    p.add_argument("--version", action="version", version=f"koi {__version__}")
    p.set_defaults(fn=daemon.cmd_status, cmd="status", all=False)  # `koi` alone = `koi status`
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND", parser_class=cli._KoiParser, prog="koi")
    cli._SUBS.clear()

    def add(name: str, help: str | None = None, **kw) -> argparse.ArgumentParser:
        """A visible command (in `koi -h`) when help is given, else one that no help or hint lists."""
        if help is not None:
            kw.setdefault("description", help[0].upper() + help[1:] + ("" if help.endswith(".") else "."))
        return sub.add_parser(name, **kw)

    # ---------------------------------------------------------------- common
    _args_status(add("status", "what koi is doing, why, and what needs you",
                     epilog="`koi` alone does the same. `koi get tickets` lists every ticket with what it waits for."))

    s = add("up", "start koi for every project (or only -p NAME), plus the dashboard")
    s.add_argument("-d", "--detach", action="store_true", help="run in the background")
    s.add_argument("--once", action="store_true", help="run a single tick (debugging)")
    s.set_defaults(fn=daemon.cmd_up)

    add("down", "stop koi, its runs, the dashboard and kAI (work is kept)").set_defaults(fn=daemon.cmd_down)

    s = add("chat", "talk to kAI, the assistant for using koi",
            epilog="Leave with /exit, or with Ctrl-b then d while it works. The next `koi chat` continues the chat.")
    s.description = ("Open kAI (Claude Code that knows koi) in this terminal. Starts its container koi-kai when needed "
                     "(needs Docker and your Claude login) and continues the last chat. It is one chat for all projects.")
    s.set_defaults(fn=chat_cmd.cmd_chat)

    s = add("idea", "give the team an idea; the builder takes it from there (the same as koi create ticket)",
            epilog="Examples: koi idea \"Dark mode\" -P 2 | koi idea \"Login fails on Safari\" --bug --details \"...\" | "
                   "koi idea \"New icons\" --ready --role uiux (already planned). " + cli.HINT)
    work.idea_args(s)
    s.set_defaults(fn=tickets.cmd_idea)

    parse.add_verbs(add, cli._KoiParser, cli._SUBS)

    _args_logs(add("logs", "what an agent did, in plain sentences (run number or ticket id), or koi's events",
                   epilog="Examples: koi logs T-12 | koi logs 40 --full | koi logs 40 --raw | koi logs --events -n 50. " + cli.HINT))

    s = add("retry", "send a ticket back to work (after Needs you)", epilog=cli.HINT)
    s.add_argument("id", nargs="?", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("--to", choices=["backlog", "planned", "in_progress", "review", "testing"])
    s.add_argument("--note", help="add a note for the agents")
    s.set_defaults(fn=tickets.cmd_retry)

    s = add("pause", "pause koi (running agents finish), or one ticket (its agent stops)")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=tickets.cmd_pause)

    s = add("resume", "resume koi, or one ticket")
    s.add_argument("id", nargs="?")
    s.add_argument("--force", action="store_true", help="also ignore a usage/budget pause and the wait after an AI service outage")
    s.set_defaults(fn=tickets.cmd_resume)

    s = add("approve", "say yes to what waits for your OK: a gate, an action, data for agents, a house rule",
            epilog="Examples: koi approve T-12 | koi approve T-12 G1 (an approval gate: the work goes on) | koi approve T-12 A1 "
                   "(an action is done; when it asks for a setting, koi shows it, asks and writes it) | koi approve DATA A1 --only 1,3 | "
                   "koi approve RULES NAME (adds the rule). Look first: koi describe todo T-12 G1. Not a yes: "
                   "koi answer T-12 \"what to change\" sends the work back, koi delete todo T-12 A1 only takes a row off the list.")
    _args_approve(s)
    parse.project_option(s)

    s = add("answer", "answer an agent's question, or say what to change on work that waits for your OK",
            epilog="Examples: koi answer T-12 \"use the blue one\" | koi answer T-12 \"make the title smaller\". "
                   "Without a text koi asks for it, in a terminal.")
    s.add_argument("id", metavar="TICKET", help="the ticket that waits")
    s.add_argument("text", nargs="*", help="what the agent gets to read")
    parse.project_option(s)
    s.set_defaults(fn=answer_cmd.cmd_answer)

    # ---------------------------------------------------------------- management
    s = add("job", "run a routine, a deploy or a data fetch now (koi get jobs lists them): run NAME",
            epilog="Deploys are jobs named deploy-ENV: koi job run deploy-dev (queues one; koi deploys it). Fetches of "
                   "data.remote are jobs named data-NAME. Only architecture_review leads to an AI run: "
                   "koi job run architecture_review files its ticket now.")
    _args_jobs(s)

    s = add("dash", "start the web dashboard in Docker (http://localhost:7777)",
            epilog="phone use: `koi dash --lan`, `koi create device` (new code), `koi get devices`, "
                   "`koi delete device ID|--all`")
    s.description = ("Start the dashboard. --lan also serves it on this machine's private network "
                     "(plain HTTP, device pairing needed) and prints a pairing code; --no-lan turns that off.")
    s.add_argument("--lan", action="store_true", help="also serve on the local network (sets dashboard_lan on) and pair a phone")
    s.add_argument("--no-lan", action="store_true", help="serve on this computer only (sets dashboard_lan off)")
    s.add_argument("--local", action="store_true", help="run it here, without Docker")
    s.add_argument("--stop", action="store_true", help="stop the dashboard container")
    s.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--host", default="127.0.0.1", help=argparse.SUPPRESS)
    s.add_argument("--port", type=int, default=0)
    s.set_defaults(fn=daemon.cmd_dash)

    # ---------------------------------------------------------------- system
    _args_init(add("init", "set up koi for a git repository", description=(
        "Set up koi for a git repository, also an empty one. In a terminal koi asks for the AI tool and opens kAI, which "
        "sets up the rest with you in a chat. When kAI cannot start (no Docker), or the project uses another tool than "
        "claude and no Claude credential is set, koi asks a few questions instead. With --yes, --no-input or without a "
        "terminal: no questions and no AI.")))

    _args_doctor(add("doctor", "check the project's setup and say what to fix"))

    s = add("update", "update koi (installed by install.sh) to the latest release or --version")
    s.description = ("Install the latest release tag (or --version X, or main when there are no "
                     "tags) with the method install.sh used, rebuild changed images, restart koi "
                     "if it was running. Reads ~/.koi/state/install.json.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="install this version (tag vX.Y.Z)")
    s.set_defaults(fn=maintenance.cmd_update)

    s = add("system", "machine-level commands: service, image, tool, brain, ci-check, uninstall")
    sys_sub = s.add_subparsers(dest="system_cmd", metavar="COMMAND", required=True, parser_class=cli._KoiParser)
    _args_service(sys_sub.add_parser("service", help="start koi at login (Linux systemd user service)",
                                     description=_SERVICE_DESC))
    _args_image(sys_sub.add_parser("image", help="build the agent image", description="Build the agent image."))
    _args_system_tool(sys_sub.add_parser("tool", help="the AI tool of new projects and its login step", description=_TOOL_DESC))
    _args_brain(sys_sub.add_parser("brain", help="brain upkeep without AI: `koi system brain maintain`",
                                   description=_BRAIN_DESC))
    _args_ci_check(sys_sub.add_parser("ci-check", help="replay the repo's CI locally", description=_CI_DESC))
    _args_uninstall(sys_sub.add_parser("uninstall", help="remove koi: containers, images, service, the tool; ~/.koi on request",
                                       description=_UNINSTALL_DESC))
    for name, parser in sys_sub.choices.items():
        cli._SUBS[name] = parser

    # internal: used by the supervisor before it restarts on new code
    add("smoke", description="Read-only: print JSON saying whether every project loads with this "
                             "code (used before a self-update restart).").set_defaults(fn=maintenance.cmd_smoke)

    cli._SUBS.update({k: v for k, v in sub.choices.items() if k not in cli._SUBS})
    return p
