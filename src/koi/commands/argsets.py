"""Argument sets shared by a command's current name and its older hidden alias (for example `koi skill` and
`koi skills`, `koi system service` and `koi service`), so both always accept the same flags."""
from __future__ import annotations

import argparse

from koi import cli, executors, workflow as w
from koi.board import STATUSES
from koi.commands.cli_help import _Choices, _verbs, _with_verbs


def _args_tool(s) -> None:
    """Which AI tool a new project uses (`koi init`, `koi project new|add`)."""
    names = executors.project_names()
    s.add_argument("--tool", choices=names, metavar="NAME",
                   help=f"AI tool the project runs on: {', '.join(names)} (default: asked in a terminal, else the "
                        "setting new_project_tool, else the one found here, claude first)")
    s.add_argument("--local-model", metavar="MODEL",
                   help="model on your own server, e.g. qwen2.5-coder:14b (tool local-ai, which needs it)")
    s.add_argument("--local-url", metavar="URL", help="address of that server (default: http://localhost:11434/v1)")


def _args_init(s, verb_note: str = "") -> None:
    s.add_argument("repo", nargs="?")
    s.add_argument("--name")
    s.add_argument("--billing", choices=["subscription", "api"], default="subscription")
    s.add_argument("--runner", choices=["docker", "local"], help="default: docker if it is running, else local")
    s.add_argument("--auto-merge", action="store_true", help="koi merges by itself after review and tests")
    s.add_argument("--verify", help='command run on the merged code before pushing, e.g. "python3 -m pytest -q"')
    s.add_argument("--branch", help="release branch name (default: detected main/master/current)")
    _args_tool(s)
    s.add_argument("-y", "--yes", action="store_true", help="don't ask and don't open kAI: accept the detected defaults, no AI")
    s.set_defaults(fn=cli.cmd_init)


def _args_service(s) -> None:
    s.add_argument("action", choices=["install", "uninstall", "status"])
    s.add_argument("--no-start", action="store_true", help="install: enable for next login, don't start now")
    s.set_defaults(fn=cli.cmd_service, cmd="service")


def _args_status(s) -> None:
    s.add_argument("-a", "--all", action="store_true", help="every open ticket, not only the first ones")
    s.set_defaults(fn=cli.cmd_status)


def _args_logs(s) -> None:
    s.add_argument("target", nargs="?", help="run number or ticket id (a list of recent runs is shown when missing)")
    only = s.add_mutually_exclusive_group()
    only.add_argument("--list", action="store_true",
                      help="only list recent runs (of TARGET when it is a ticket id), without asking")
    only.add_argument("--events", action="store_true",
                      help="every event koi recorded, with its whole text, newest last (of TARGET when it is a ticket id)")
    only.add_argument("--raw", action="store_true",
                      help="every tool call as the agent sent it, instead of plain sentences")
    s.add_argument("--full", action="store_true", help="what the agent thought in full, not one shortened line each")
    s.add_argument("-n", "--limit", type=int, default=15, metavar="N",
                   help="--list, --events: how many (default 15)")
    s.set_defaults(fn=cli.cmd_logs)


def _args_goal(s) -> None:
    s.add_argument("text", nargs="*", help="the idea (asked for when missing, in a terminal)")
    s.add_argument("--details")
    s.add_argument("-P", "--priority", type=int, default=3)
    s.add_argument("--bug", action="store_true", help="a bug or hotfix (kind: bug) instead of a feature")
    s.set_defaults(fn=cli.cmd_goal)


def _args_new(s) -> None:
    s.add_argument("title", nargs="+")
    s.add_argument("--body-file")
    s.add_argument("--status", choices=["backlog", "planned"], default="backlog")
    s.add_argument("--role", default="auto")
    s.add_argument("-P", "--priority", type=int, default=3)
    s.add_argument("--hotfix", action="store_true",
                   help="hotfix lane: branch from the release branch, merge there and release a patch")
    s.add_argument("--depends", help="comma-separated ticket ids")
    s.set_defaults(fn=cli.cmd_new)


def _args_show(s) -> None:
    s.add_argument("id", nargs="?", help="ticket id, release or summary")
    s.add_argument("--full", action="store_true", help="everything: the ticket's text, decisions, runs, handoff and proof")
    s.add_argument("-n", "--decisions", dest="limit", type=int, metavar="N",
                   help="how many decisions (default 5); prints everything, like --full")
    s.set_defaults(fn=cli.cmd_show)


def _args_why(s) -> None:
    s.add_argument("id", nargs="?", help="ticket id, usage or release")
    s.add_argument("--limit", type=int, default=10, help="how many decisions (default 10)")
    s.set_defaults(fn=cli.cmd_why)


def _args_queue(s) -> None:
    s.add_argument("--json", action="store_true", help="print the saved queue snapshot as JSON")
    s.set_defaults(fn=cli.cmd_queue)


def _args_doctor(s) -> None:
    s.add_argument("-a", "--all", action="store_true", help="list the passed checks too, one line each")
    s.set_defaults(fn=cli.cmd_doctor)


def _args_actions(s) -> None:
    s.add_argument("action", choices=["list", "resolve", "apply"], nargs="?", default="list")
    s.add_argument("id", nargs="?", help="ticket id (resolve, apply)")
    s.add_argument("action_id", nargs="?", help="action id such as A1 (resolve, apply)")
    s.add_argument("--yes", "-y", action="store_true", help="apply without asking")
    s.set_defaults(fn=cli.cmd_actions)


def _args_drop(s) -> None:
    s.add_argument("id", nargs="?", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("-r", "--reason", help="why it will not be done (asked for in a terminal)")
    s.add_argument("--parts", action=argparse.BooleanOptionalAction, default=None,
                   help="a split ticket: also drop its open parts, or keep them (asked for in a terminal)")
    s.set_defaults(fn=cli.cmd_drop)


def _args_undrop(s) -> None:
    s.add_argument("id", nargs="?", help="ticket (a list to pick from is shown when missing)")
    s.set_defaults(fn=cli.cmd_undrop)


def _args_todo(s) -> None:
    s.add_argument("action", nargs="?", default="ls", choices=_Choices(["ls", "answer", "show", "done", "apply"], ["list", "resolve"]))
    s.add_argument("id", nargs="?", help="ticket id, DATA or RULES (show, done, apply), DEPLOY or TOOLS (show, done)")
    s.add_argument("action_id", nargs="?", help="item id such as A1, a deploy environment or a rule name (show, done, apply), question Q1 (answer) or gate G1")
    s.add_argument("text", nargs="*", help="answer: your answer or change (asked for when missing, in a terminal)")
    s.add_argument("--defaults", action="store_true", help="answer: take the default of every open question")
    s.add_argument("--only", metavar="N,N", help="apply DATA A1: only these numbers of its list (or none)")
    s.add_argument("--yes", "-y", action="store_true", help="apply without asking")
    s.add_argument("-v", "--verbose", action="store_true", help="ls: why and how for each item")
    s.add_argument("--json", action="store_true", help="ls: machine-readable output")
    s.set_defaults(fn=_with_verbs(cli.cmd_actions, {"ls": "list", "done": "resolve"}), cmd="todo")


def _args_move(s) -> None:
    s.add_argument("id", nargs="?")
    s.add_argument("status", nargs="?", choices=cli._AnyStatus(STATUSES))
    s.set_defaults(fn=cli.cmd_move)


def _args_brain(s) -> None:
    s.add_argument("action", choices=["maintain"])
    s.set_defaults(fn=cli.cmd_brain, cmd="brain")


def _args_jobs(s) -> None:
    s.add_argument("action", choices=_verbs(["ls", "show", "run"], {"ls": "list"}))
    s.add_argument("name", nargs="?", help="routine name (for show and run)")
    s.add_argument("--json", action="store_true", help="machine-readable output (ls, show)")
    s.add_argument("--yes", "-y", action="store_true", help="run: deploy to a release environment without asking")
    s.set_defaults(fn=_with_verbs(cli.cmd_jobs, {"ls": "list"}))


def _args_workflow(s) -> None:
    s.description = ("The stages a ticket goes through. `show` prints them and whether they are valid "
                     "(--yaml: the full text, to change and give to `set`); "
                     "`set --from FILE` replaces the workflow with a preset name or a YAML list of stages; "
                     "`edit` opens the workflow in $VISUAL/$EDITOR; both write it only when valid. "
                     "`preset NAME` switches to a preset. A saved change prints the steps before and after; "
                     "with --dry-run `set` and `preset` run every check and print the steps, but save nothing. "
                     "Removing a stage that tickets sit in is refused unless --move-to STAGE names a "
                     "stage that stays; the tickets then move, with a log line. "
                     "Nothing is deleted, and nothing changes while the engine runs one of those tickets.")
    s.add_argument("action", nargs="?", choices=["show", "set", "edit", "preset"])
    s.add_argument("arg", nargs="?", metavar="NAME", choices=w.PRESETS, help="preset name (for preset only)")
    s.add_argument("--from", dest="from_file", metavar="FILE", help="set: read the workflow from FILE (- = standard input)")
    s.add_argument("--yaml", action="store_true", help="show: print the stages as YAML, ready for set --from")
    s.add_argument("--move-to", metavar="STAGE", help="set/edit/preset: where tickets in a removed stage go")
    s.add_argument("--dry-run", action="store_true", help="set/preset: show the steps before and after, save nothing")
    s.add_argument("--stage", metavar="ID", help="edit: change only this stage (with --tool), no editor")
    s.add_argument("--tool", metavar="NAME",
                   help="edit --stage ID: the stage's agent tool (e.g. claude, codex, copilot, gemini); `default` = the project's tool")
    s.set_defaults(fn=cli.cmd_workflow)


def _args_role(s) -> None:
    s.add_argument("action", choices=_verbs(["ls", "show", "set", "edit", "diff", "reset"], {"ls": "list"}))
    s.add_argument("name", nargs="?", metavar="NAME", help="role name (not for ls): letters, digits, - and _")
    s.add_argument("--from", dest="from_file", metavar="FILE",
                   help="set: read the role's prompt from FILE (- = standard input)")
    s.add_argument("--yes", action="store_true", help="reset: also delete a custom role (one with no built-in)")
    s.set_defaults(fn=_with_verbs(cli.cmd_role, {"ls": "list"}))


def _args_rule(s) -> None:
    s.add_argument("action", choices=_verbs(["ls", "add", "edit", "rm"], {"ls": "list", "rm": "remove"}))
    s.add_argument("name", nargs="?", metavar="NAME", help="rule name: lower case letters, digits and -")
    s.add_argument("text", nargs="*", default=[], metavar="TEXT", help="add, edit: the rule, one line of at most 300 characters")
    s.set_defaults(fn=_with_verbs(cli.cmd_rule, {"ls": "list", "rm": "remove"}))


def _args_issues(s) -> None:
    s.add_argument("action", choices=["sync"])
    s.set_defaults(fn=cli.cmd_issues, cmd="issues")


def _args_ci_check(s) -> None:
    s.add_argument("--ref", default="HEAD", help="committed ref to check")
    s.add_argument("--repo", default=".", help="repository (default: current directory)")
    s.add_argument("--python", action="append", help="python version override, e.g. 3.12 (repeatable)")
    s.add_argument("--cpus", type=int, help=argparse.SUPPRESS)
    s.set_defaults(fn=cli.cmd_ci_check, cmd="ci-check")


def _args_skills(s) -> None:
    s.add_argument("action", nargs="?", choices=_verbs(["ls", "add", "rm", "assign"], {"ls": "list", "rm": "remove"}))
    s.add_argument("names", nargs="*", metavar="ARG", help="add: PATH or GitHub address; rm: NAME; assign: ROLE then skill NAMEs")
    s.add_argument("--json", action="store_true", help="ls: print JSON")
    s.add_argument("--force", action="store_true", help="add: replace a user skill of the same name")
    s.add_argument("--yes", "-y", action="store_true",
                   help="add: copy from GitHub without asking; needs the address with the commit that add printed")
    s.add_argument("--clear", action="store_true", help="assign: remove the role's skill list")
    s.add_argument("-p", "--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="assign/ls: this project's level (same as the global -p NAME); without it: machine-wide")
    s.set_defaults(fn=_with_verbs(cli.cmd_skills, {"ls": "list", "rm": "remove"}))


def _args_image(s) -> None:
    s.add_argument("action", choices=["build"])
    s.add_argument("--tag")
    s.add_argument("--no-browser", action="store_true",
                   help="skip headless Chromium and the koi-shot helper (smaller image)")
    s.add_argument("--tools", metavar="LIST",
                   help="agent CLIs to install, comma-separated: claude, codex, copilot, gemini (default: the variable KOI_TOOLS, the "
                        "setting new_project_tool, what the projects need and what the image already has)")
    s.set_defaults(fn=cli.cmd_image, cmd="image")


def _args_system_tool(s) -> None:
    s.add_argument("names", nargs="?", metavar="NAMES",
                   help=f"{', '.join(executors.project_names())}; several with commas: the first is for new projects, all "
                        "get their login step (default: the saved choice, else asked in a terminal, else the one found here)")
    s.set_defaults(fn=cli.cmd_tool, cmd="tool")


def _args_uninstall(s) -> None:
    s.add_argument("--purge", action="store_true", help="also delete ~/.koi without asking")
    s.add_argument("--dry-run", action="store_true", help="only list what would be done")
    s.set_defaults(fn=cli.cmd_uninstall, cmd="uninstall")


_SERVICE_DESC = "Start koi at login with a systemd user service (Linux)."
_BRAIN_DESC = ("`maintain` splits oversize notes into an index plus sub-notes, archives old Log/Decisions entries, "
               "corrects the paths of moved files and adds unlisted files in the map notes, refreshes the code "
               "skeleton (brain.skeleton) and lists what "
               "still needs a human. koi also does this on its own while paused and after merges.")
_TOOL_DESC = ("Choose the AI tool of new projects on this machine (setting new_project_tool) and show its login step. "
              "Without NAMES a saved choice is only shown. Existing projects keep their tool.")
_UNINSTALL_DESC = ("Stop koi, remove koi-* containers, koi-agent, dashboard and kAI images, the login service and the "
                   "tool install. ~/.koi (tickets, history, .env tokens under config/) is kept unless you confirm "
                   "in a terminal or pass --purge. Project repositories are never touched.")
_CI_DESC = ("Replay the repo's CI locally: clean clone, scrubbed env, one run per runtime version "
            "(exit 0 ok, 1 failed, 3 install failed, 4 runtime missing).")


def _args_config(s) -> None:
    s.add_argument("action", nargs="?", choices=_verbs(["get", "set", "unset", "ls", "edit", "path"], {"ls": "list"}))
    s.add_argument("key", nargs="?", metavar="KEY", help="setting key (edit: which FILE)")
    s.add_argument("value", nargs="?", metavar="VALUE", help="set: the new value")
    s.add_argument("--stdin", action="store_true", help="set: read the value from stdin (for secrets)")
    s.add_argument("-a", "--all", action="store_true",
                   help="ls: every setting, not only those that differ from their default")
    s.add_argument("--group", help="ls: only this group")
    s.add_argument("--place", help="ls: only this place (commands, gates, rules, data, knowledge, tools, koi)")
    s.add_argument("--show-origin", action="store_true",
                   help="get: print `value<TAB>origin` (project, machine-wide or built-in default; secrets: never the value)")
    s.add_argument("--global", dest="glob", action="store_true",
                   help="get/set/unset: the machine-wide level (koi.yaml `defaults:` for project keys, secrets.env for secrets)")
    s.add_argument("--project", dest="project", metavar="NAME", default=argparse.SUPPRESS,
                   help="get/set/unset: this project's level (same as -p NAME)")
    s.set_defaults(fn=_with_verbs(cli.cmd_config, {"ls": "list"}))


def _args_models(s) -> None:
    s.add_argument("--role", help="only this role (planner, programmer, ...)")
    s.add_argument("-a", "--all", action="store_true",
                   help="every table (scores, effort, damage, escalations) with all rows")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.set_defaults(fn=cli.cmd_models)
