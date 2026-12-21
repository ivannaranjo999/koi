"""The koi argument parser (`koi.cli._build_parser` re-exports it)."""
from __future__ import annotations

import argparse
import textwrap
from pathlib import Path
from koi import __version__
from koi import workflow as w
from koi.board import STATUSES
from koi import cli


def _hint_for(msg: str) -> str:
    """A next step for a runtime error we know about (empty when we don't)."""
    if msg.startswith("no ticket "):
        return "Try `koi status -a` to list the ticket ids."
    return ""


def _build_parser() -> argparse.ArgumentParser:
    p = cli._KoiParser(prog="koi", description="A self-hosted software team of Claude Code agents.")
    p.add_argument("-p", "--project", help="project name (default: the one whose repo you are in)")
    p.add_argument("--no-input", action="store_true",
                   help="never ask questions, even in a terminal: a missing argument is an error")
    p.add_argument("--version", action="version", version=f"koi {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    cli._SUBS.clear()

    s = sub.add_parser("init", help="set up koi for a git repository")
    s.add_argument("repo", nargs="?")
    s.add_argument("--name")
    s.add_argument("--billing", choices=["subscription", "api"], default="subscription")
    s.add_argument("--runner", choices=["docker", "local"], help="default: docker if it is running, else local")
    s.add_argument("--auto-merge", action="store_true", help="koi merges by itself after review and tests")
    s.add_argument("--verify", help='command run on the merged code before pushing, e.g. "python3 -m pytest -q"')
    s.add_argument("--branch", help="release branch name (default: detected main/master/current)")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask: accept the detected defaults")
    s.set_defaults(fn=cli.cmd_init)

    s = sub.add_parser("up", help="start koi for every project (or only -p NAME), plus the dashboard")
    s.add_argument("-d", "--detach", action="store_true", help="run in the background")
    s.add_argument("--once", action="store_true", help="run a single tick (debugging)")
    s.set_defaults(fn=cli.cmd_up)

    s = sub.add_parser("service", help="start koi at login (Linux systemd user service)")
    s.add_argument("action", choices=["install", "uninstall", "status"])
    s.add_argument("--no-start", action="store_true", help="install: enable for next login, don't start now")
    s.set_defaults(fn=cli.cmd_service)

    sub.add_parser("down", help="stop koi and its runs (work is kept)").set_defaults(fn=cli.cmd_down)

    s = sub.add_parser("dash", help="start the web dashboard in Docker (http://localhost:7777)",
                       description="Start the dashboard. --lan also serves it on this machine's private network "
                       "(plain HTTP, device pairing needed) and prints a pairing code; --no-lan turns that off.",
                       epilog="phone use: `koi dash --lan`, `koi dash pair` (new code), `koi dash devices`, "
                       "`koi dash revoke ID|--all`")
    s.add_argument("--lan", action="store_true", help="also serve on the local network (sets dashboard_lan on) and pair a phone")
    s.add_argument("--no-lan", action="store_true", help="serve on this computer only (sets dashboard_lan off)")
    s.add_argument("--local", action="store_true", help="run it here, without Docker")
    s.add_argument("--stop", action="store_true", help="stop the dashboard container")
    s.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--host", default="127.0.0.1", help=argparse.SUPPRESS)
    s.add_argument("--port", type=int, default=0)
    s.set_defaults(fn=cli.cmd_dash)
    ds = s.add_subparsers(dest="dash_cmd")
    ds.add_parser("pair", help="print a one-time pairing code and the pairing URL")
    ds.add_parser("devices", help="list paired devices")
    r = ds.add_parser("revoke", help="sign a paired device out")
    r.add_argument("id", nargs="?", help="device ID from `koi dash devices`")
    r.add_argument("--all", action="store_true", help="revoke every device")

    s = sub.add_parser("project", help="list projects, create a new one from an idea, or add a repository",
                       epilog="`new` and `add` without a name/path: " + cli.HINT)
    s.add_argument("action", choices=["list", "new", "add"])
    s.add_argument("target", nargs="?", help="new: project name · add: path to a git repository")
    s.add_argument("--idea", help="new: the first idea for the planner")
    s.add_argument("--name", help="add: project name (default: the folder name)")
    s.add_argument("--auto-merge", action="store_true", help="add: koi merges by itself")
    s.add_argument("--no-auto-merge", action="store_true", help="new: you merge instead of koi")
    s.add_argument("--verify", help="add: test command run on merged code before pushing")
    s.add_argument("--runner", choices=["docker", "local"], help="add: default docker if it is running, else local")
    s.add_argument("--branch", help="add: release branch name (default: detected)")
    s.add_argument("-y", "--yes", action="store_true", help="add: don't ask, accept the detected defaults")
    s.set_defaults(fn=cli.cmd_project)

    from koi import settings as settings_mod

    s = sub.add_parser(
        "config", help="show and change settings (interactive menu without arguments)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=textwrap.fill("Read and change koi's settings. Keys without a dot live in config/koi.yaml (all projects), "
                    "dotted keys in config/projects/<n>.yaml (-p NAME), UPPER_CASE secrets in config/secrets.env "
                    "(with -p NAME: config/projects/<n>.env). Changes keep comments, are validated, backed up to "
                    "state/config-backups/ and apply the next time koi starts. Avoid secrets on the command "
                    "line: use --stdin or let koi ask (hidden). A project setting resolves project > machine-wide "
                    "(`defaults:` in koi.yaml, `set --global`) > built-in default; `get --show-origin` and `list` show which. "
                    "Without a flag, set/unset act on the project of the current repo (or -p/--project NAME, KOI_PROJECT).", 100),
        epilog="edit FILE is one of:\n" + "".join(f"  {k:<16} {v}\n" for k, v in cli.CONFIG_FILES.items()) + "\n"
               + settings_mod.epilog())
    s.add_argument("action", nargs="?", choices=["get", "set", "unset", "list", "edit", "path"])
    s.add_argument("key", nargs="?", metavar="KEY", help="setting key (edit: which FILE)")
    s.add_argument("value", nargs="?", metavar="VALUE", help="set: the new value")
    s.add_argument("--stdin", action="store_true", help="set: read the value from stdin (for secrets)")
    s.add_argument("--group", help="list: only this group")
    s.add_argument("--show-origin", action="store_true",
                   help="get: print `value<TAB>origin` (project, machine-wide or built-in default; secrets: never the value)")
    s.add_argument("--global", dest="glob", action="store_true",
                   help="get/set/unset: the machine-wide level (koi.yaml `defaults:` for project keys, secrets.env for secrets)")
    s.add_argument("--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="get/set/unset: this project's level (same as -p NAME)")
    s.set_defaults(fn=cli.cmd_config)

    s = sub.add_parser("status", help="tickets, runs and recent events")
    s.add_argument("-a", "--all", action="store_true", help="include done tickets")
    s.set_defaults(fn=cli.cmd_status)

    for name in ("idea", "goal"):
        s = sub.add_parser(name, help="give the team an idea; the planner takes it from there", epilog=cli.HINT)
        s.add_argument("text", nargs="*", help="the idea (asked for when missing, in a terminal)")
        s.add_argument("--details")
        s.add_argument("--priority", type=int, default=3)
        s.add_argument("--bug", action="store_true", help="a bug or hotfix (kind: bug) instead of a feature")
        s.set_defaults(fn=cli.cmd_goal)

    s = sub.add_parser("new", help="add a ticket")
    s.add_argument("title", nargs="+")
    s.add_argument("--body-file")
    s.add_argument("--status", choices=["backlog", "planned"], default="backlog")
    s.add_argument("--role", default="auto")
    s.add_argument("--priority", type=int, default=3)
    s.add_argument("--hotfix", action="store_true",
                   help="hotfix lane: branch from the release branch, merge there and release a patch")
    s.add_argument("--depends", help="comma-separated ticket ids")
    s.set_defaults(fn=cli.cmd_new)

    s = sub.add_parser("show", help="show a ticket, its latest handoff and runs", epilog=cli.HINT)
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cli.cmd_show)

    s = sub.add_parser("why", help="why koi did what it did with a ticket (latest decisions in plain words)", epilog=cli.HINT)
    s.add_argument("id", nargs="?")
    s.add_argument("--limit", type=int, default=10, help="how many decisions (default 10)")
    s.set_defaults(fn=cli.cmd_why)

    s = sub.add_parser("queue", help="the queue: what runs now, what is next and what waits, with the reason", epilog=cli.HINT)
    s.add_argument("--json", action="store_true", help="print the saved queue snapshot as JSON")
    s.set_defaults(fn=cli.cmd_queue)

    s = sub.add_parser("actions", help="list or resolve what agents asked you to do (human_actions)")
    s.add_argument("action", choices=["list", "resolve", "apply"], nargs="?", default="list")
    s.add_argument("id", nargs="?", help="ticket id (resolve, apply)")
    s.add_argument("action_id", nargs="?", help="action id such as A1 (resolve, apply)")
    s.add_argument("--yes", "-y", action="store_true", help="apply without asking")
    s.set_defaults(fn=cli.cmd_actions)

    s = sub.add_parser("retry", help="send a ticket back to work (after needs_human)", epilog=cli.HINT)
    s.add_argument("id", nargs="?", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("--to", choices=["backlog", "planned", "in_progress", "review", "testing"])
    s.add_argument("--note", help="add a note for the agents")
    s.set_defaults(fn=cli.cmd_retry)

    s = sub.add_parser("done", help="mark a ticket done", epilog=cli.HINT)
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=lambda a: cli.cmd_set_status(a, "done", "marked done"))

    s = sub.add_parser("move", help="set a ticket's status", epilog=cli.HINT)
    s.add_argument("id", nargs="?")
    s.add_argument("status", nargs="?", choices=cli._AnyStatus(STATUSES))
    s.set_defaults(fn=cli.cmd_move)

    s = sub.add_parser("pause", help="pause koi, or one ticket")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cli.cmd_pause)

    s = sub.add_parser("resume", help="resume koi, or one ticket")
    s.add_argument("id", nargs="?")
    s.add_argument("--force", action="store_true", help="also ignore a usage/budget pause")
    s.set_defaults(fn=cli.cmd_resume)

    s = sub.add_parser("usage", help="show your Claude subscription usage (free)")
    s.add_argument("--full", action="store_true")
    s.set_defaults(fn=cli.cmd_usage)

    s = sub.add_parser("brain", help="brain upkeep without AI: `koi brain maintain`",
                       description="`maintain` splits oversize notes into an index plus sub-notes, archives old Log/Decisions entries, adds unlisted files to the map notes, refreshes the code skeleton "
                                   "(brain.skeleton) and lists what still needs a human. koi also does this "
                                   "on its own while paused and after merges.")
    s.add_argument("action", choices=["maintain"])
    s.set_defaults(fn=cli.cmd_brain)

    s = sub.add_parser("cost", help="spend per role, per ticket and the 5 most expensive runs")
    s.add_argument("period", nargs="?", choices=["today", "week", "month"], default="month")
    s.add_argument("--overhead", action="store_true",
                   help="multi-agent overhead per ticket and stage, split vs unsplit, parallel overlap (free)")
    s.add_argument("--json", action="store_true", help="machine-readable output (with --overhead)")
    s.set_defaults(fn=cli.cmd_cost)

    s = sub.add_parser("digest", help="what happened and what comes next, plain text (free)")
    s.add_argument("--mark", action="store_true", help="remember now as the start of the next digest")
    s.set_defaults(fn=cli.cmd_digest)

    s = sub.add_parser("jobs", help="routines (idle jobs and other recurring work): list, show or run one now (free)")
    s.add_argument("action", choices=["list", "show", "run"])
    s.add_argument("name", nargs="?", help="routine name (for show and run)")
    s.add_argument("--json", action="store_true", help="machine-readable output (list, show)")
    s.set_defaults(fn=cli.cmd_jobs)

    s = sub.add_parser("issues", help="issue mirror: `koi issues sync` pushes every ticket to the git host's issues now")
    s.add_argument("action", choices=["sync"])
    s.set_defaults(fn=cli.cmd_issues)

    s = sub.add_parser("models", help="learned model scores per role and what koi would pick now, plus the overhead section (free; the overhead section ignores --role)")
    s.add_argument("--role", help="only this role (planner, programmer, ...)")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.set_defaults(fn=cli.cmd_models)

    s = sub.add_parser("release", help="release the work branch: version bump, changelog, tag, push",
                       description="Merge release-branch hotfixes back, bump the version (from CHANGELOG.md "
                                   "## Unreleased unless --version), roll the changelog, commit `Release vX.Y.Z`, "
                                   "verify, fast-forward the release branch, tag and push. Never forces.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="release this version instead of the computed one")
    s.set_defaults(fn=cli.cmd_release)

    s = sub.add_parser("logs", help="readable transcript of a run (run number or ticket id)", epilog=cli.HINT)
    s.add_argument("target", nargs="?", help="run number or ticket id (a list of recent runs is shown when missing)")
    s.set_defaults(fn=cli.cmd_logs)

    sub.add_parser("doctor", help="check the project's setup and say what to fix").set_defaults(fn=cli.cmd_doctor)
    s = sub.add_parser("ci-check", help="replay the repo's CI locally: clean clone, scrubbed env, one run per "
                       "runtime version (exit 0 ok, 1 failed, 3 install failed, 4 runtime missing)")
    s.add_argument("--ref", default="HEAD", help="committed ref to check")
    s.add_argument("--repo", default=".", help="repository (default: current directory)")
    s.add_argument("--python", action="append", help="python version override, e.g. 3.12 (repeatable)")
    s.set_defaults(fn=cli.cmd_ci_check)
    # hidden (no help=): used by the supervisor before it restarts on new code
    sub.add_parser("smoke", description="Read-only: print JSON saying whether every project loads with this "
                                        "code (used before a self-update restart).").set_defaults(fn=cli.cmd_smoke)

    s = sub.add_parser("role", help="list and override agent role prompts for this project",
                       epilog="Overrides live in ~/.koi/projects/<n>/roles/NAME.md; a new NAME makes a custom role. "
                              "Agents of a role read the file on their next run.")
    s.add_argument("action", choices=["list", "edit", "reset", "diff"])
    s.add_argument("name", nargs="?", metavar="NAME", help="role name (not for list): letters, digits, - and _")
    s.add_argument("--yes", action="store_true", help="reset: also delete a custom role (one with no built-in)")
    s.set_defaults(fn=cli.cmd_role)

    s = sub.add_parser("workflow", help="show, edit or switch the project's pipeline (stages)",
                       description="The stages a ticket goes through. `show` prints them and whether they are valid; "
                                   "`edit` opens the workflow in $VISUAL/$EDITOR and writes it only when valid; "
                                   "`preset NAME` switches to a preset. Removing a stage that tickets sit in is refused "
                                   "unless --move-to STAGE names a stage that stays; the tickets then move, with a log line. "
                                   "Nothing is deleted, and nothing changes while the engine runs one of those tickets.",
                       epilog="The workflow lives in the project file (`workflow:`); see `koi config path`.")
    s.add_argument("action", nargs="?", choices=["show", "edit", "preset"])
    s.add_argument("arg", nargs="?", metavar="NAME", choices=w.PRESETS, help="preset name (for preset only)")
    s.add_argument("--move-to", metavar="STAGE", help="edit/preset: where tickets in a removed stage go")
    s.add_argument("--stage", metavar="ID", help="edit: change only this stage (with --tool), no editor")
    s.add_argument("--tool", metavar="NAME",
                   help="edit --stage ID: the stage's agent tool (e.g. claude, codex); `default` = the project's tool")
    s.set_defaults(fn=cli.cmd_workflow)

    s = sub.add_parser("mcp", help="manage the MCP servers agents may use (list, add, edit, remove, enable, disable, assign, import, test, status, usage)",
                       description="The MCP server registry. Without -p the server is defined machine-wide "
                                   "(`defaults:` in koi.yaml); with -p NAME in that project. `assign` sets the "
                                   "servers one workflow stage may use (needs a project). Secret values are asked "
                                   "with a hidden prompt (or --secret-from-env) and stored only in secrets.env / "
                                   "projects/<n>.env (mode 600); they are never shown. A server marked "
                                   "--writes-outside-repo needs a person's approval per stage (y/N, or --approve).",
                       epilog="Examples: koi mcp add docs --url https://x.example/mcp --secret-header Authorization=DOCS_TOKEN | "
                              "koi mcp assign build docs -p demo | koi mcp list -p demo | koi mcp test docs -p demo | koi mcp status -p demo | koi mcp usage docs --period month")
    s.add_argument("action", nargs="?", choices=["list", "add", "edit", "remove", "enable", "disable", "assign", "import", "test", "status", "usage"])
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
    s.set_defaults(fn=cli.cmd_mcp)

    s = sub.add_parser("skills", help="manage skills (list, add, remove, assign)",
                       description="Skills are folders with a SKILL.md that a role's runs get (see docs/roles.md: Skills). "
                                   "`list` shows each skill's source, the roles that get it and its token cost. "
                                   "`add PATH` copies a local folder into config/skills/ (no network). `remove NAME` "
                                   "deletes one of your own skills. `assign ROLE NAME...` sets the list for a role: "
                                   "machine-wide, or with -p NAME for one project (--clear removes it). "
                                   "`koi doctor` shows what each role gets and flags broken skills.",
                       epilog="Examples: koi skills list --json | koi skills add ~/src/my-skill | "
                              "koi skills assign programmer my-skill -p demo | koi skills assign programmer --clear")
    s.add_argument("action", nargs="?", choices=["list", "add", "remove", "assign"])
    s.add_argument("names", nargs="*", metavar="ARG", help="add: PATH; remove: NAME; assign: ROLE then skill NAMEs")
    s.add_argument("--json", action="store_true", help="list: print JSON")
    s.add_argument("--force", action="store_true", help="add: replace a user skill of the same name")
    s.add_argument("--clear", action="store_true", help="assign: remove the role's skill list")
    s.add_argument("-p", "--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="assign/list: this project's level (same as the global -p NAME); without it: machine-wide")
    s.set_defaults(fn=cli.cmd_skills)

    s = sub.add_parser("image", help="agent image")
    s.add_argument("action", choices=["build"])
    s.add_argument("--tag")
    s.add_argument("--no-browser", action="store_true",
                   help="skip headless Chromium and the koi-shot helper (smaller image)")
    s.add_argument("--tools", metavar="LIST",
                   help="agent CLIs to install, comma-separated: claude, codex (default: claude only)")
    s.set_defaults(fn=cli.cmd_image)

    s = sub.add_parser("update", help="update koi (installed by install.sh) to the latest release or --version",
                       description="Install the latest release tag (or --version X, or main when there are no "
                                   "tags) with the method install.sh used, rebuild changed images, restart koi "
                                   "if it was running. Reads ~/.koi/state/install.json.")
    s.add_argument("--version", dest="version", metavar="X.Y.Z", help="install this version (tag vX.Y.Z)")
    s.set_defaults(fn=cli.cmd_update)

    s = sub.add_parser("uninstall", help="remove koi: containers, images, service, the tool; ~/.koi on request",
                       description="Stop koi, remove koi-* containers, koi-agent and dashboard images, the login "
                                   "service and the tool install. ~/.koi (tickets, history, .env tokens under config/) is kept "
                                   "unless you confirm in a terminal or pass --purge. Project repositories are "
                                   "never touched.")
    s.add_argument("--purge", action="store_true", help="also delete ~/.koi without asking")
    s.add_argument("--dry-run", action="store_true", help="only list what would be done")
    s.set_defaults(fn=cli.cmd_uninstall)

    cli._SUBS.update(sub.choices)
    return p
