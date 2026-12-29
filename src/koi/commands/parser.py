"""The koi argument parser.

A short list of common commands on top, then `koi VERB THING [NAME]` from the verb table (`koi.things`), then noun
groups that use the same verbs everywhere (add, edit, rm, ...), then system commands.
`koi` alone shows the status.
The shared argument sets live in `argsets`, the help text and verb aliases in `cli_help`.
"""
from __future__ import annotations

import argparse
import textwrap
from pathlib import Path
from koi import __version__
from koi import cli
from koi.commands import answer_cmd, chat_cmd, config_cmd, daemon, maintenance, reports, tickets, workflow_cmd
from koi.commands.cli_help import _TopHelp, _verbs, _with_verbs
from koi.things import parse, work
from koi.commands.argsets import (
    _args_brain,
    _args_ci_check, _args_config,
    _args_approve,
    _args_doctor,
    _args_image,
    _args_init, _args_tool,
    _args_jobs,
    _args_role, _args_rule,
    _args_service,
    _args_skills,
    _args_logs, _args_status, _args_system_tool,
    _args_uninstall,
    _args_workflow,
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
    s = add("project", "create a project from an idea, or add a repository",
            epilog="`new` and `add` without a name/path: " + cli.HINT)
    s.add_argument("action", choices=["new", "add"])
    s.add_argument("target", nargs="?", help="new: project name; add: path to a git repository")
    s.add_argument("--idea", help="new: the first idea for the builder")
    s.add_argument("--name", help="add: project name (default: the folder name)")
    s.add_argument("--auto-merge", action="store_true", help="add: koi merges by itself")
    s.add_argument("--no-auto-merge", action="store_true", help="new: you merge instead of koi")
    s.add_argument("--verify", help="add: test command run on merged code before pushing")
    s.add_argument("--runner", choices=["docker", "local"], help="add: default docker if it is running, else local")
    s.add_argument("--branch", help="add: release branch name (default: detected)")
    _args_tool(s)
    s.add_argument("--billing", choices=["subscription", "api"], default="subscription", help=argparse.SUPPRESS)
    s.add_argument("-y", "--yes", action="store_true", help="don't ask, accept the detected defaults")
    s.set_defaults(fn=daemon.cmd_project)

    from koi import settings_text

    s = add(
        "config", "change settings (interactive menu without arguments)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="edit FILE is one of:\n" + "".join(f"  {k:<16} {v}\n" for k, v in config_cmd.CONFIG_FILES.items()) + "\n"
               + settings_text.epilog())
    s.description = textwrap.fill(
        "Change koi's settings; `koi get config` shows them. Keys without a dot live in config/koi.yaml (all projects), "
        "dotted keys in config/projects/<n>.yaml (-p NAME), UPPER_CASE secrets in config/secrets.env "
        "(with -p NAME: config/projects/<n>.env). Changes keep comments, are validated, backed up to "
        "state/config-backups/ and apply the next time koi starts. Avoid secrets on the command "
        "line: use --stdin or let koi ask (hidden). A project setting resolves project > machine-wide "
        "(`defaults:` in koi.yaml, `set --global`) > built-in default; `koi get config` shows which. "
        "Without a flag, set/unset act on the project of the current repo (or -p/--project NAME, KOI_PROJECT).", 100)
    _args_config(s)

    s = add("workflow", "set, edit or switch the project's pipeline (stages)",
            epilog="The workflow lives in the project file (`workflow:`); see `koi get config --path`.")
    _args_workflow(s)

    s = add("role", "override agent role prompts for this project",
            epilog="Overrides live in ~/.koi/projects/<n>/roles/NAME.md; a new NAME makes a custom role. "
                   "Agents of a role read the file on their next run.")
    _args_role(s)

    _args_rule(add("rule", "the project's house rules: every agent follows them, the reviewer checks each change",
                   epilog='Example: koi rule add one-text-builder "One function builds each user-facing text."'))

    mcp_verbs = ["add", "edit", "rm", "enable", "disable", "assign", "import", "test"]
    s = add("mcp", "manage the MCP servers agents may use",
            epilog="Examples: koi mcp add docs --url https://x.example/mcp --secret-header Authorization=DOCS_TOKEN | "
                   "koi mcp assign build docs -p demo | koi get mcp -p demo | koi mcp test docs -p demo | "
                   "koi describe mcp docs -p demo --period month")
    s.description = ("The MCP server registry. Without -p the server is defined machine-wide "
                     "(`defaults:` in koi.yaml); with -p NAME in that project. `assign` sets the "
                     "servers one workflow stage may use (needs a project). Secret values are asked "
                     "with a hidden prompt (or --secret-from-env) and stored only in secrets.env / "
                     "projects/<n>.env (mode 600); they are never shown. A server marked "
                     "--writes-outside-repo needs a person's approval per stage (y/N, or --approve).")
    s.add_argument("action", nargs="?", choices=_verbs(mcp_verbs, {"rm": "remove"}))
    s.add_argument("names", nargs="*", metavar="NAME", help="server name (test: one, default all enabled; assign: STAGE then SERVER names)")
    s.add_argument("--transport", choices=["stdio", "http", "sse"], help="add/edit (default stdio, or http with --url)")
    s.add_argument("--command", help="add/edit: the program of a stdio server")
    s.add_argument("--arg", action="append", help="add/edit: one argument of the command (repeat; replaces the old list)")
    s.add_argument("--url", help="add/edit: the url of an http/sse server")
    s.add_argument("--env", action="append", metavar="NAME=VALUE", help="add/edit: plain environment value (repeat)")
    s.add_argument("--header", action="append", metavar="NAME=VALUE", help="add/edit: plain header (http/sse; repeat)")
    s.add_argument("--secret-env", action="append", metavar="NAME", help="add/edit: environment variable holding a secret (repeat)")
    s.add_argument("--secret-header", action="append", metavar="HEADER=NAME", help="add/edit: header filled from the secret variable NAME (repeat)")
    s.add_argument("--secret-from-env", action="append", metavar="[NAME=]VAR",
                   help="add/edit: read a secret's value from the environment variable VAR instead of asking")
    s.add_argument("--description", help="add/edit: one line about the server")
    s.add_argument("--writes-outside-repo", dest="writes_outside_repo", action=argparse.BooleanOptionalAction, default=None,
                   help="add/edit: the server can change things outside the repository (each stage needs approval)")
    s.add_argument("--from", dest="from_file", metavar="FILE", type=Path,
                   help="import: read only this file (.toml = Codex style, otherwise JSON with mcpServers)")
    s.add_argument("--store-secrets", action="store_true",
                   help="import: copy secret values found in the source into the .env file without asking")
    s.add_argument("--no-test", dest="no_test", action="store_true", help="add/edit: skip the health check afterwards")
    s.add_argument("--approve", action="store_true", help="assign: approve writes-outside-repo servers for this stage (a person decided)")
    s.add_argument("-p", "--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="this project's level (same as the global -p NAME); without it: machine-wide (assign: the repo's project)")
    s.set_defaults(fn=_with_verbs(workflow_cmd.cmd_mcp, {"rm": "remove"}))

    s = add("skill", "manage skills: the folders with a SKILL.md that a role's runs get")
    s.description = ("Skills are folders with a SKILL.md that a role's runs get (see docs/roles.md: Skills). "
                     "`koi get skills` shows each skill and the roles whose runs get it. `add PATH` copies a local folder into config/skills/; `add ADDRESS` a folder on GitHub: "
                     "koi shows its text, licence, files and scripts, asks, and keeps the commit. `rm NAME` "
                     "deletes one of your own skills. `assign ROLE NAME...` sets the list for a role: "
                     "machine-wide, or with -p NAME for one project (--clear removes it). "
                     "`koi doctor` shows what each role gets and flags broken skills.")
    s.epilog = ("Examples: koi skill add ~/src/my-skill | "
                "koi skill add https://github.com/OWNER/REPO/tree/main/skills/my-skill | "
                "koi skill assign builder my-skill -p demo | koi skill assign builder --clear")
    _args_skills(s)

    s = add("job", "run a routine, a deploy or a data fetch now (koi get jobs lists them): run NAME",
            epilog="Deploys are jobs named deploy-ENV: koi job run deploy-dev (queues one; koi deploys it). Fetches of "
                   "data.remote are jobs named data-NAME. Only architecture_review leads to an AI run: "
                   "koi job run architecture_review files its ticket now.")
    _args_jobs(s)

    s = add("dash", "start the web dashboard in Docker (http://localhost:7777)",
            epilog="phone use: `koi dash --lan`, `koi dash pair` (new code), `koi get devices`, "
                   "`koi dash revoke ID|--all`")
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
    ds = s.add_subparsers(dest="dash_cmd", metavar="{pair,revoke}")
    ds.add_parser("pair", help="print a one-time pairing code and the pairing URL")
    r = ds.add_parser("revoke", help="sign a paired device out")
    r.add_argument("id", nargs="?", help="device ID from `koi get devices`")
    r.add_argument("--all", action="store_true", help="revoke every device")

    # ---------------------------------------------------------------- system
    _args_init(add("init", "set up koi for a git repository", description=(
        "Set up koi for a git repository, also an empty one. In a terminal koi asks for the AI tool and opens kAI, which "
        "sets up the rest with you in a chat. When kAI cannot start (no Docker), or the project uses another tool than "
        "claude and no Claude credential is set, koi asks a few questions instead. With --yes, --no-input or without a "
        "terminal: no questions and no AI.")))

    s = add("release", "release the work branch: version bump, changelog, tag, push")
    s.description = ("Merge release-branch hotfixes back, bump the version (from CHANGELOG.md "
                     "## Unreleased, or the ticket titles when there is no CHANGELOG.md, unless --version), "
                     "roll the changelog, commit `Release vX.Y.Z`, "
                     "verify, fast-forward the release branch, tag and push. Never forces.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="release this version instead of the computed one")
    s.set_defaults(fn=reports.cmd_release)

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
