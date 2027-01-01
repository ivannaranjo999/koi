"""Argument sets of the commands with many flags, one function per command (`parser` calls them)."""
from __future__ import annotations

from koi import executors, project_kind
from koi.commands import daemon, maintenance, reports, todo_cmd


def _args_tool(s) -> None:
    """Which AI tool a new project uses (`koi init`, `koi create project`)."""
    names = executors.project_names()
    s.add_argument("--tool", choices=names, metavar="NAME",
                   help=f"AI tool the project runs on: {', '.join(names)} (default: asked in a terminal, else the "
                        "setting new_project_tool, else the one found here, claude first)")
    s.add_argument("--local-model", metavar="MODEL",
                   help="model on your own server, e.g. qwen2.5-coder:14b (tool local-ai, which needs it)")
    s.add_argument("--local-url", metavar="URL", help="address of that server (default: http://localhost:11434/v1)")


def _args_changes(s, only: str = "") -> None:
    """What kind of project it is (`koi init`, `koi create project --repo`)."""
    s.add_argument("--changes", choices=project_kind.CHOICES,
                   help=f"{only}small: only small changes, koi files no ideas of its own; normal: changes of any size "
                        "(default: small for a repository with code and a history, else normal)")


def _args_init(s) -> None:
    s.add_argument("repo", nargs="?")
    s.add_argument("--name")
    s.add_argument("--billing", choices=["subscription", "api"], default="subscription")
    s.add_argument("--runner", choices=["docker", "local"], help="default: docker if it is running, else local")
    s.add_argument("--auto-merge", action="store_true", help="koi merges by itself after review and tests")
    s.add_argument("--verify", help='command run on the merged code before pushing, e.g. "python3 -m pytest -q"')
    s.add_argument("--branch", help="release branch name (default: detected main/master/current); in an existing project "
                                      "the branch tickets start from and go back to (default: the project's own)")
    _args_changes(s)
    _args_tool(s)
    s.add_argument("-y", "--yes", action="store_true", help="don't ask and don't open kAI: accept the detected defaults, no AI")
    s.set_defaults(fn=daemon.cmd_init)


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
    s.add_argument("id", metavar="TICKET", help="ticket, DATA, RULES or PROJECT-TOOLS")
    s.add_argument("action_id", nargs="?", metavar="ITEM",
                   help="item id such as G1, A1 or a rule name (not needed when only one thing on the ticket waits)")
    s.add_argument("--only", metavar="N,N", help="DATA A1: only these numbers of its list (or none)")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask before a setting, data, a rule or project tools are saved")
    s.set_defaults(fn=todo_cmd.cmd_approve)


def _args_uninstall(s) -> None:
    s.add_argument("--purge", action="store_true", help="also delete ~/.koi without asking")
    s.add_argument("--dry-run", action="store_true", help="only list what would be done")
    s.set_defaults(fn=maintenance.cmd_uninstall)


_UNINSTALL_DESC = ("Stop koi, remove koi-* containers, koi-agent, dashboard and kAI images, the login service and the "
                   "tool install. ~/.koi (tickets, history, .env tokens under config/) is kept unless you confirm "
                   "in a terminal or pass --purge. Project repositories are never touched.")
