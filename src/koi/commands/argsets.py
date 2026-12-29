"""Argument sets of the commands with many flags, one function per command (`parser` calls them)."""
from __future__ import annotations

import argparse

from koi import executors
from koi.commands import (
    daemon, reports, maintenance, workflow_cmd, first_tool_cmd, todo_cmd, job_cmd,
)
from koi.commands.cli_help import _verbs, _with_verbs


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
    s.set_defaults(fn=daemon.cmd_init)


def _args_service(s) -> None:
    s.add_argument("action", choices=["install", "uninstall", "status"])
    s.add_argument("--no-start", action="store_true", help="install: enable for next login, don't start now")
    s.set_defaults(fn=daemon.cmd_service, cmd="service")


def _args_status(s) -> None:
    s.add_argument("-a", "--all", action="store_true", help="every open ticket, not only the first ones")
    s.set_defaults(fn=daemon.cmd_status)


def _args_logs(s) -> None:
    s.add_argument("target", nargs="?", help="run number or ticket id (a list to pick from is shown when missing)")
    only = s.add_mutually_exclusive_group()
    only.add_argument("--events", action="store_true",
                      help="every event koi recorded, with its whole text, newest last (of TARGET when it is a ticket id)")
    only.add_argument("--raw", action="store_true",
                      help="every tool call as the agent sent it, instead of plain sentences")
    s.add_argument("--full", action="store_true", help="what the agent thought in full, not one shortened line each")
    s.add_argument("-n", "--limit", type=int, default=15, metavar="N",
                   help="--events: how many (default 15)")
    s.set_defaults(fn=reports.cmd_logs)


def _args_doctor(s) -> None:
    s.add_argument("-a", "--all", action="store_true", help="list the passed checks too, one line each")
    s.set_defaults(fn=maintenance.cmd_doctor)


def _args_approve(s) -> None:
    s.add_argument("id", metavar="TICKET", help="ticket, DATA or RULES")
    s.add_argument("action_id", nargs="?", metavar="ITEM",
                   help="item id such as G1, A1 or a rule name (not needed when only one thing on the ticket waits)")
    s.add_argument("--only", metavar="N,N", help="DATA A1: only these numbers of its list (or none)")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask before a setting, data or a rule is saved")
    s.set_defaults(fn=todo_cmd.cmd_approve)


def _args_brain(s) -> None:
    s.add_argument("action", choices=["maintain"])
    s.set_defaults(fn=reports.cmd_brain, cmd="brain")


def _args_jobs(s) -> None:
    s.add_argument("action", nargs="?", choices=["run"])
    s.add_argument("name", nargs="?", help="its name in koi get jobs")
    s.add_argument("--yes", "-y", action="store_true", help="run: deploy to a release environment without asking")
    s.set_defaults(fn=job_cmd.cmd_jobs)


def _args_ci_check(s) -> None:
    s.add_argument("--ref", default="HEAD", help="committed ref to check")
    s.add_argument("--repo", default=".", help="repository (default: current directory)")
    s.add_argument("--python", action="append", help="python version override, e.g. 3.12 (repeatable)")
    s.add_argument("--cpus", type=int, help=argparse.SUPPRESS)
    s.set_defaults(fn=maintenance.cmd_ci_check, cmd="ci-check")


def _args_skills(s) -> None:
    s.add_argument("action", nargs="?", choices=_verbs(["add", "rm"], {"rm": "remove"}))
    s.add_argument("names", nargs="*", metavar="ARG", help="add: PATH or GitHub address; rm: NAME")
    s.add_argument("--force", action="store_true", help="add: replace a user skill of the same name")
    s.add_argument("--yes", "-y", action="store_true",
                   help="add: copy from GitHub without asking; needs the address with the commit that add printed")
    s.set_defaults(fn=_with_verbs(workflow_cmd.cmd_skills, {"rm": "remove"}))


def _args_image(s) -> None:
    s.add_argument("action", choices=["build"])
    s.add_argument("--tag")
    s.add_argument("--no-browser", action="store_true",
                   help="skip headless Chromium and the koi-shot helper (smaller image)")
    s.add_argument("--tools", metavar="LIST",
                   help="agent CLIs to install, comma-separated: claude, codex, copilot, gemini (default: the variable KOI_TOOLS, the "
                        "setting new_project_tool, what the projects need and what the image already has)")
    s.set_defaults(fn=maintenance.cmd_image, cmd="image")


def _args_system_tool(s) -> None:
    s.add_argument("names", nargs="?", metavar="NAMES",
                   help=f"{', '.join(executors.project_names())}; several with commas: the first is for new projects, all "
                        "get their login step (default: the saved choice, else asked in a terminal, else the one found here)")
    s.set_defaults(fn=first_tool_cmd.cmd_tool, cmd="tool")


def _args_uninstall(s) -> None:
    s.add_argument("--purge", action="store_true", help="also delete ~/.koi without asking")
    s.add_argument("--dry-run", action="store_true", help="only list what would be done")
    s.set_defaults(fn=maintenance.cmd_uninstall, cmd="uninstall")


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
