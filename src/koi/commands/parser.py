"""The koi argument parser (`koi.cli._build_parser` re-exports it).

The command line is laid out like docker's: a short list of common commands on top, then noun groups
that use the same verbs everywhere (ls, show, add, edit, rm, ...), then reports and system commands.
`koi` alone shows the status. Every older command name still works as a hidden alias
(`cli_help.COMMAND_ALIASES`), so scripts and habits keep working; help only shows the current names.
The shared argument sets live in `argsets`, the help text and verb aliases in `cli_help`.
"""
from __future__ import annotations

import argparse
import textwrap
from pathlib import Path
from koi import __version__
from koi import workflow as w
from koi.board import STATUSES
from koi import cli
from koi.commands.cli_help import _Choices, _TopHelp, _verbs, _with_verbs
from koi.commands.argsets import (  # noqa: F401
    _args_actions,
    _args_brain,
    _args_ci_check,
    _args_goal,
    _args_image,
    _args_init,
    _args_issues,
    _args_jobs,
    _args_move,
    _args_new,
    _args_queue,
    _args_service,
    _args_skills,
    _args_status,
    _args_uninstall,
    _args_why,
    _BRAIN_DESC,
    _CI_DESC,
    _SERVICE_DESC,
    _UNINSTALL_DESC,
)


def _hint_for(msg: str) -> str:
    """A next step for a runtime error we know about (empty when we don't)."""
    if msg.startswith("no ticket "):
        return "Try `koi ls -a` to list the ticket ids."
    return ""


def _build_parser() -> argparse.ArgumentParser:
    p = cli._KoiParser(prog="koi", description="A self-hosted software team of Claude Code agents.",
                       usage="koi [-p PROJECT] COMMAND [ARGS]", add_help=False)
    p.add_argument("-h", "--help", action=_TopHelp, nargs=0, help=argparse.SUPPRESS)
    p.add_argument("-p", "--project", help="project name (default: the one whose repo you are in)")
    p.add_argument("--no-input", action="store_true",
                   help="never ask questions, even in a terminal: a missing argument is an error")
    p.add_argument("--version", action="version", version=f"koi {__version__}")
    p.set_defaults(fn=cli.cmd_status, cmd="status", all=False)  # `koi` alone = `koi status`
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND", parser_class=cli._KoiParser, prog="koi")
    cli._SUBS.clear()

    def add(name: str, help: str | None = None, **kw) -> argparse.ArgumentParser:
        """A visible command (in `koi -h`) when help is given, else a hidden alias."""
        if help is not None:
            kw.setdefault("description", help[0].upper() + help[1:] + ("" if help.endswith(".") else "."))
        return sub.add_parser(name, **kw)

    # ---------------------------------------------------------------- common
    _args_status(add("status", "what koi is doing, why, and what needs you",
                     epilog="`koi` alone does the same. `koi ls` lists every ticket with what it waits for."))

    s = add("up", "start koi for every project (or only -p NAME), plus the dashboard")
    s.add_argument("-d", "--detach", action="store_true", help="run in the background")
    s.add_argument("--once", action="store_true", help="run a single tick (debugging)")
    s.set_defaults(fn=cli.cmd_up)

    add("down", "stop koi, its runs, the dashboard and kAI (work is kept)").set_defaults(fn=cli.cmd_down)

    s = add("chat", "talk to kAI, the assistant for using koi",
            epilog="Leave with /exit, or with Ctrl-b then d while it works. The next `koi chat` continues the chat.")
    s.description = ("Open kAI (Claude Code that knows koi) in this terminal. Starts its container koi-kai when needed "
                     "(needs Docker and your Claude login) and continues the last chat. It is one chat for all projects.")
    s.set_defaults(fn=cli.cmd_chat)

    s = add("idea", "give the team an idea; the planner takes it from there",
            epilog="Examples: koi idea \"Dark mode\" -P 2 | koi idea \"Login fails on Safari\" --bug --details \"...\" | "
                   "koi idea \"Bump deps\" --ready --role programmer (skips the planner). " + cli.HINT)
    s.add_argument("text", nargs="*", help="the idea (asked for when missing, in a terminal)")
    s.add_argument("--details", help="more text for the planner")
    s.add_argument("--details-file", dest="body_file", metavar="FILE", help="read the ticket body from FILE")
    s.add_argument("-P", "--priority", type=int, default=3, help="1 (most urgent) to 5; default 3")
    s.add_argument("--bug", action="store_true", help="a bug: released on its own as a hotfix when done")
    s.add_argument("--ready", action="store_true", help="already planned: skip the planner")
    s.add_argument("--role", default="auto", help="--ready: who builds it (default: koi decides)")
    s.add_argument("--depends", metavar="IDS", help="comma-separated ticket ids it must wait for")
    s.add_argument("--hotfix", action="store_true",
                   help="hotfix lane: branch from the release branch, merge there and release a patch")
    s.set_defaults(fn=cli.cmd_idea)

    s = add("ls", "list tickets and what each one waits for",
            epilog="Without filters: every ticket that is not done, the ones closest to done first. "
                   "Examples: koi ls --bug | koi ls -s backlog -P 1 | koi ls --parent T-311 | koi ls -q")
    s.add_argument("-a", "--all", action="store_true", help="include done tickets")
    s.add_argument("-s", "--status", action="append", metavar="STATUS",
                   help="only this status (repeat or comma-separate: -s testing,review)")
    s.add_argument("-P", "--priority", action="append", metavar="N", help="only this priority (repeat or comma-separate)")
    s.add_argument("--bug", action="store_true", help="only bugs")
    s.add_argument("--parent", metavar="ID", help="only the parts of this split ticket")
    s.add_argument("-q", "--quiet", action="store_true", help="only the ids")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.add_argument("--queue", action="store_true", help="the queue view: running now, next up, and waiting by reason")
    s.set_defaults(fn=cli.cmd_ls)

    s = add("show", "show a ticket, its latest decisions, handoff and runs",
            epilog="`koi show release` shows the latest release decisions. " + cli.HINT)
    s.add_argument("id", nargs="?")
    s.add_argument("-n", "--decisions", dest="limit", type=int, default=5, metavar="N",
                   help="how many decisions (default 5)")
    s.set_defaults(fn=cli.cmd_show)

    s = add("logs", "readable transcript of a run (run number or ticket id)", epilog=cli.HINT)
    s.add_argument("target", nargs="?", help="run number or ticket id (a list of recent runs is shown when missing)")
    s.set_defaults(fn=cli.cmd_logs)

    s = add("edit", "change a ticket's priority, kind, title or status",
            epilog="Examples: koi edit T-12 -P 1 | koi edit 12 --kind bug | koi edit T-12 --status done | "
                   "koi edit T-12 --title \"Shorter title\". Without a flag, in a terminal, koi asks for the status.")
    s.add_argument("id", nargs="?")
    s.add_argument("-P", "--priority", type=int, help="1 (most urgent) to 5; only while the ticket is backlog or planned")
    s.add_argument("--kind", choices=["feature", "bug", "chore"])
    s.add_argument("--title")
    s.add_argument("--status", choices=cli._AnyStatus(STATUSES), metavar="STATUS",
                   help="move it: " + ", ".join(STATUSES))
    s.set_defaults(fn=cli.cmd_edit)

    s = add("retry", "send a ticket back to work (after Needs you)", epilog=cli.HINT)
    s.add_argument("id", nargs="?", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("--to", choices=["backlog", "planned", "in_progress", "review", "testing"])
    s.add_argument("--note", help="add a note for the agents")
    s.set_defaults(fn=cli.cmd_retry)

    s = add("pause", "pause koi (running agents finish), or one ticket (its agent stops)")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cli.cmd_pause)

    s = add("resume", "resume koi, or one ticket")
    s.add_argument("id", nargs="?")
    s.add_argument("--force", action="store_true", help="also ignore a usage/budget pause")
    s.set_defaults(fn=cli.cmd_resume)

    s = add("todo", "what agents asked you to do (Needs you)",
            epilog="Examples: koi todo | koi todo done T-12 A1 | koi todo apply T-12 A1 (writes the setting it asks for, then done). "
                   "Rows of ticket DATA are data paths for agents: koi todo show DATA A1 | koi todo apply DATA A1 --only 1,3 "
                   "| koi todo done DATA R2 (skip, never asked again). "
                   "A failed deploy is a row of ticket DEPLOY: koi todo show DEPLOY dev | koi todo done DEPLOY dev (dismiss) | "
                   "koi job run deploy-dev (again). A failed fetch of data.remote is DATA F-NAME (show, done; again: koi job run data-NAME). "
                   "Planner questions: koi todo answer T-12 Q1 \"keep it\" | koi todo answer T-12 Q1 (asks, Enter takes "
                   "the default) | koi todo answer T-12 --defaults. A question that `waits` holds its ticket until you "
                   "answer; one that `goes on` does not. Approval gates: koi todo show T-12 G1 | koi todo done T-12 G1 "
                   "(OK) | koi todo answer T-12 G1 \"smaller title\" (send back).")
    s.add_argument("action", nargs="?", default="ls", choices=_Choices(["ls", "answer", "show", "done", "apply"], ["list", "resolve"]))
    s.add_argument("id", nargs="?", help="ticket id, DATA (show, done, apply) or DEPLOY (show, done)")
    s.add_argument("action_id", nargs="?", help="item id such as A1 or a deploy environment (show, done, apply), question Q1 (answer) or gate G1")
    s.add_argument("text", nargs="*", help="answer: your answer or change (asked for when missing, in a terminal)")
    s.add_argument("--defaults", action="store_true", help="answer: take the default of every open question")
    s.add_argument("--only", metavar="N,N", help="apply DATA A1: only these numbers of its list (or none)")
    s.add_argument("--yes", "-y", action="store_true", help="apply without asking")
    s.add_argument("-v", "--verbose", action="store_true", help="ls: why and how for each item")
    s.set_defaults(fn=_with_verbs(cli.cmd_actions, {"ls": "list", "done": "resolve"}), cmd="todo")

    # ---------------------------------------------------------------- management
    s = add("project", "list projects, create a new one from an idea, or add a repository",
            epilog="`new` and `add` without a name/path: " + cli.HINT)
    s.add_argument("action", choices=_verbs(["ls", "new", "add"], {"ls": "list"}))
    s.add_argument("target", nargs="?", help="new: project name; add: path to a git repository")
    s.add_argument("--idea", help="new: the first idea for the planner")
    s.add_argument("--name", help="add: project name (default: the folder name)")
    s.add_argument("--auto-merge", action="store_true", help="add: koi merges by itself")
    s.add_argument("--no-auto-merge", action="store_true", help="new: you merge instead of koi")
    s.add_argument("--verify", help="add: test command run on merged code before pushing")
    s.add_argument("--runner", choices=["docker", "local"], help="add: default docker if it is running, else local")
    s.add_argument("--branch", help="add: release branch name (default: detected)")
    s.add_argument("--billing", choices=["subscription", "api"], default="subscription", help=argparse.SUPPRESS)
    s.add_argument("-y", "--yes", action="store_true", help="add: don't ask, accept the detected defaults")
    s.set_defaults(fn=_with_verbs(cli.cmd_project, {"ls": "list"}))

    from koi import settings as settings_mod

    s = add(
        "config", "show and change settings (interactive menu without arguments)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="edit FILE is one of:\n" + "".join(f"  {k:<16} {v}\n" for k, v in cli.CONFIG_FILES.items()) + "\n"
               + settings_mod.epilog())
    s.description = textwrap.fill(
        "Read and change koi's settings. Keys without a dot live in config/koi.yaml (all projects), "
        "dotted keys in config/projects/<n>.yaml (-p NAME), UPPER_CASE secrets in config/secrets.env "
        "(with -p NAME: config/projects/<n>.env). Changes keep comments, are validated, backed up to "
        "state/config-backups/ and apply the next time koi starts. Avoid secrets on the command "
        "line: use --stdin or let koi ask (hidden). A project setting resolves project > machine-wide "
        "(`defaults:` in koi.yaml, `set --global`) > built-in default; `get --show-origin` and `ls` show which. "
        "Without a flag, set/unset act on the project of the current repo (or -p/--project NAME, KOI_PROJECT).", 100)
    s.add_argument("action", nargs="?", choices=_verbs(["get", "set", "unset", "ls", "edit", "path"], {"ls": "list"}))
    s.add_argument("key", nargs="?", metavar="KEY", help="setting key (edit: which FILE)")
    s.add_argument("value", nargs="?", metavar="VALUE", help="set: the new value")
    s.add_argument("--stdin", action="store_true", help="set: read the value from stdin (for secrets)")
    s.add_argument("--group", help="ls: only this group")
    s.add_argument("--place", help="ls: only this place (commands, gates, rules, data, knowledge, tools, koi)")
    s.add_argument("--show-origin", action="store_true",
                   help="get: print `value<TAB>origin` (project, machine-wide or built-in default; secrets: never the value)")
    s.add_argument("--global", dest="glob", action="store_true",
                   help="get/set/unset: the machine-wide level (koi.yaml `defaults:` for project keys, secrets.env for secrets)")
    s.add_argument("--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="get/set/unset: this project's level (same as -p NAME)")
    s.set_defaults(fn=_with_verbs(cli.cmd_config, {"ls": "list"}))

    s = add("workflow", "show, edit or switch the project's pipeline (stages)",
            epilog="The workflow lives in the project file (`workflow:`); see `koi config path`.")
    s.description = ("The stages a ticket goes through. `show` prints them and whether they are valid; "
                     "`edit` opens the workflow in $VISUAL/$EDITOR and writes it only when valid; "
                     "`preset NAME` switches to a preset. Removing a stage that tickets sit in is refused "
                     "unless --move-to STAGE names a stage that stays; the tickets then move, with a log line. "
                     "Nothing is deleted, and nothing changes while the engine runs one of those tickets.")
    s.add_argument("action", nargs="?", choices=["show", "edit", "preset"])
    s.add_argument("arg", nargs="?", metavar="NAME", choices=w.PRESETS, help="preset name (for preset only)")
    s.add_argument("--move-to", metavar="STAGE", help="edit/preset: where tickets in a removed stage go")
    s.add_argument("--stage", metavar="ID", help="edit: change only this stage (with --tool), no editor")
    s.add_argument("--tool", metavar="NAME",
                   help="edit --stage ID: the stage's agent tool (e.g. claude, codex); `default` = the project's tool")
    s.set_defaults(fn=cli.cmd_workflow)

    s = add("role", "list and override agent role prompts for this project",
            epilog="Overrides live in ~/.koi/projects/<n>/roles/NAME.md; a new NAME makes a custom role. "
                   "Agents of a role read the file on their next run.")
    s.add_argument("action", choices=_verbs(["ls", "edit", "diff", "reset"], {"ls": "list"}))
    s.add_argument("name", nargs="?", metavar="NAME", help="role name (not for ls): letters, digits, - and _")
    s.add_argument("--yes", action="store_true", help="reset: also delete a custom role (one with no built-in)")
    s.set_defaults(fn=_with_verbs(cli.cmd_role, {"ls": "list"}))

    mcp_verbs = ["ls", "add", "edit", "rm", "enable", "disable", "assign", "import", "test", "status", "usage"]
    s = add("mcp", "manage the MCP servers agents may use",
            epilog="Examples: koi mcp add docs --url https://x.example/mcp --secret-header Authorization=DOCS_TOKEN | "
                   "koi mcp assign build docs -p demo | koi mcp ls -p demo | koi mcp test docs -p demo | "
                   "koi mcp status -p demo | koi mcp usage docs --period month")
    s.description = ("The MCP server registry. Without -p the server is defined machine-wide "
                     "(`defaults:` in koi.yaml); with -p NAME in that project. `assign` sets the "
                     "servers one workflow stage may use (needs a project). Secret values are asked "
                     "with a hidden prompt (or --secret-from-env) and stored only in secrets.env / "
                     "projects/<n>.env (mode 600); they are never shown. A server marked "
                     "--writes-outside-repo needs a person's approval per stage (y/N, or --approve).")
    s.add_argument("action", nargs="?", choices=_verbs(mcp_verbs, {"ls": "list", "rm": "remove"}))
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
    s.add_argument("--period", choices=["today", "week", "month"], default="week", help="usage: the period to report (default week)")
    s.add_argument("--json", action="store_true", help="usage: print the report as JSON")
    s.add_argument("--approve", action="store_true", help="assign: approve writes-outside-repo servers for this stage (a person decided)")
    s.add_argument("-p", "--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="this project's level (same as the global -p NAME); without it: machine-wide (assign: the repo's project)")
    s.set_defaults(fn=_with_verbs(cli.cmd_mcp, {"ls": "list", "rm": "remove"}))

    s = add("skill", "manage skills: the folders with a SKILL.md that a role's runs get")
    s.description = ("Skills are folders with a SKILL.md that a role's runs get (see docs/roles.md: Skills). "
                     "`ls` shows each skill's source, the roles that get it and its token cost. "
                     "`add PATH` copies a local folder into config/skills/ (no network). `rm NAME` "
                     "deletes one of your own skills. `assign ROLE NAME...` sets the list for a role: "
                     "machine-wide, or with -p NAME for one project (--clear removes it). "
                     "`koi doctor` shows what each role gets and flags broken skills.")
    s.epilog = ("Examples: koi skill ls --json | koi skill add ~/src/my-skill | "
                "koi skill assign programmer my-skill -p demo | koi skill assign programmer --clear")
    _args_skills(s)

    s = add("job", "routines (free housekeeping, no AI), deploys and data fetches: ls, show NAME, run NAME",
            epilog="Deploys are jobs named deploy-ENV: koi job show deploy-dev (history) | koi job run deploy-dev "
                   "(queues one; koi deploys it). Fetches of data.remote are jobs named data-NAME: the same verbs.")
    _args_jobs(s)

    s = add("dash", "start the web dashboard in Docker (http://localhost:7777)",
            epilog="phone use: `koi dash --lan`, `koi dash pair` (new code), `koi dash devices`, "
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
    s.set_defaults(fn=cli.cmd_dash)
    ds = s.add_subparsers(dest="dash_cmd", metavar="{pair,devices,revoke}")
    ds.add_parser("pair", help="print a one-time pairing code and the pairing URL")
    ds.add_parser("devices", help="list paired devices")
    r = ds.add_parser("revoke", help="sign a paired device out")
    r.add_argument("id", nargs="?", help="device ID from `koi dash devices`")
    r.add_argument("--all", action="store_true", help="revoke every device")

    # ---------------------------------------------------------------- reports
    s = add("usage", "show your Claude subscription usage (free)")
    s.add_argument("--full", action="store_true", help="also the raw /usage text")
    s.set_defaults(fn=cli.cmd_usage)

    s = add("cost", "spend per role, per ticket and the 5 most expensive runs")
    s.add_argument("period", nargs="?", choices=["today", "week", "month"], default="month")
    s.add_argument("--overhead", action="store_true",
                   help="multi-agent overhead per ticket and stage, split vs unsplit, parallel overlap (free)")
    s.add_argument("-a", "--all", action="store_true", help="every row (default: the top 10)")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.set_defaults(fn=cli.cmd_cost)

    s = add("models", "what koi would pick now per role, and the learned scores behind it (free)",
            epilog="The multi-agent overhead report is `koi cost --overhead`.")
    s.add_argument("--role", help="only this role (planner, programmer, ...)")
    s.add_argument("-a", "--all", action="store_true", help="also rows without judged runs")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.set_defaults(fn=cli.cmd_models)

    s = add("digest", "what happened and what comes next, plain text (free)")
    s.add_argument("--mark", action="store_true", help="remember now as the start of the next digest")
    s.set_defaults(fn=cli.cmd_digest)

    # ---------------------------------------------------------------- system
    _args_init(add("init", "set up koi for a git repository", description=(
        "Set up koi for a git repository, also an empty one. In a terminal koi registers it with what it detects and "
        "opens kAI, which sets up the rest with you in a chat. When kAI cannot start (no Docker, no Claude login), "
        "koi asks a few questions instead. With --yes, --no-input or without a terminal: no questions and no AI.")))

    s = add("release", "release the work branch: version bump, changelog, tag, push")
    s.description = ("Merge release-branch hotfixes back, bump the version (from CHANGELOG.md "
                     "## Unreleased, or the ticket titles when there is no CHANGELOG.md, unless --version), "
                     "roll the changelog, commit `Release vX.Y.Z`, "
                     "verify, fast-forward the release branch, tag and push. Never forces.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="release this version instead of the computed one")
    s.set_defaults(fn=cli.cmd_release)

    add("doctor", "check the project's setup and say what to fix").set_defaults(fn=cli.cmd_doctor)

    s = add("update", "update koi (installed by install.sh) to the latest release or --version")
    s.description = ("Install the latest release tag (or --version X, or main when there are no "
                     "tags) with the method install.sh used, rebuild changed images, restart koi "
                     "if it was running. Reads ~/.koi/state/install.json.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="install this version (tag vX.Y.Z)")
    s.set_defaults(fn=cli.cmd_update)

    s = add("system", "machine-level commands: service, image, brain, issues, ci-check, uninstall")
    sys_sub = s.add_subparsers(dest="system_cmd", metavar="COMMAND", required=True, parser_class=cli._KoiParser)
    _args_service(sys_sub.add_parser("service", help="start koi at login (Linux systemd user service)",
                                     description=_SERVICE_DESC))
    _args_image(sys_sub.add_parser("image", help="build the agent image", description="Build the agent image."))
    _args_brain(sys_sub.add_parser("brain", help="brain upkeep without AI: `koi system brain maintain`",
                                   description=_BRAIN_DESC))
    _args_issues(sys_sub.add_parser("issues", help="issue mirror: `sync` pushes every ticket to the git host's issues now",
                                    description="Push every ticket to the git host's issues now."))
    _args_ci_check(sys_sub.add_parser("ci-check", help="replay the repo's CI locally", description=_CI_DESC))
    _args_uninstall(sys_sub.add_parser("uninstall", help="remove koi: containers, images, service, the tool; ~/.koi on request",
                                       description=_UNINSTALL_DESC))
    for name, parser in sys_sub.choices.items():
        cli._SUBS[name] = parser

    # ---------------------------------------------------------------- hidden aliases (older names)
    _args_goal(add("goal"))
    _args_new(add("new"))
    _args_why(add("why"))
    _args_queue(add("queue"))
    s = add("done")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=lambda a: cli.cmd_set_status(a, "done", "marked done"))
    _args_move(add("move"))
    _args_actions(add("actions"))
    _args_jobs(add("jobs"))
    _args_skills(add("skills"))
    _args_service(add("service", description=_SERVICE_DESC))
    _args_image(add("image", description="Build the agent image."))
    _args_brain(add("brain", description=_BRAIN_DESC))
    _args_issues(add("issues"))
    _args_ci_check(add("ci-check", description=_CI_DESC))
    _args_uninstall(add("uninstall", description=_UNINSTALL_DESC))
    # internal: used by the supervisor before it restarts on new code
    add("smoke", description="Read-only: print JSON saying whether every project loads with this "
                             "code (used before a self-update restart).").set_defaults(fn=cli.cmd_smoke)

    cli._SUBS.update({k: v for k, v in sub.choices.items() if k not in cli._SUBS})
    return p


