"""The `koi` command inside kAI's container (`KOI_KAI=1`): what works there and what needs the host.

The container has `~/.koi` (its secrets hidden) and read-only repositories, but no Docker, no systemd and
another pid namespace. Every command is classified here, the verbs of the table (`koi.things`) there; tests/test_kai_inside.py fails for a new one that is not.
"""
from __future__ import annotations

import json
import os
import shlex

from koi import paths
from koi.commands.cli_help import VERB_ALIASES
from koi.things import table

# Work on ~/.koi (tickets, settings, history), or only read.
WORKS = frozenset("status idea logs retry pause resume approve answer skill doctor smoke".split())
# Need Docker, systemd, a writable repository, the secrets or the installed koi of the host. `system tool` looks for the
# AI tools of the machine it runs on; in the container `koi set config new_project_tool NAME` does the rest.
HOST = frozenset("""up down chat dash init release update
    system service image tool brain ci-check uninstall""".split())
# Groups where it depends on the verb: verb -> works here.
MIXED: dict[str, dict[str, bool]] = {
    "project": {"new": False, "add": False},
    "job": {"run": False},
    "mcp": {"add": True, "edit": True, "rm": True, "enable": True, "disable": True,
            "import": True, "test": False},  # test starts the server in the agent image
}

# What `_pid_alive` answers for a running koi. The real pid belongs to another namespace, where the same number
# can be one of kAI's own processes. No process can have this one, so signalling it always fails.
NO_SUCH_PID = 2**31 - 1


def inside() -> bool:
    return os.environ.get("KOI_KAI") == "1"


def supervisor_pid() -> int | None:
    """NO_SUCH_PID while `state.json` says koi runs and is fresh, else None."""
    from koi.web.common import is_fresh

    try:
        sup = json.loads(paths.state_json().read_text())["supervisor"]
        return NO_SUCH_PID if sup.get("running") and is_fresh(sup) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def works_here(args) -> bool:
    """Whether the parsed command can run in the container. An unknown command cannot."""
    action = getattr(args, "action", None)
    if thing := getattr(args, "thing", None):
        return table.find(thing).verbs[args.cmd].in_kai
    if args.cmd in table.verbs():
        return True  # no thing: it lists the things
    if args.cmd in MIXED:
        # no verb: the command prints its own usage error
        return action is None or MIXED[args.cmd].get(VERB_ALIASES.get(action, action), False)
    return args.cmd in WORKS


def refusal(args, argv: list[str]) -> str | None:
    """Why this command cannot run here, or None."""
    if works_here(args):
        return None
    thing = getattr(args, "thing", None)
    instead = table.find(thing).verbs[args.cmd].instead if thing else ""
    return on_host(shlex.join(["koi", *argv])) + (f"\nhere: {instead}" if instead else "")


def on_host(command: str) -> str:
    return f"this does not work inside kAI's container; run this on your computer: {command}"


def check_secret(key: str, project: str | None = None) -> None:
    """Raise ValueError inside the container: a secret is never written there (nor its value repeated)."""
    if inside():
        where = f"-p {shlex.quote(project)} " if project else ""
        raise ValueError(f"secrets are hidden from kAI; run this on your computer: koi {where}set config {key}")


def secret_state(is_set: bool, missing: str = "not set") -> str:
    """The word for a secret in lists. The container sees empty files, so there "not set" would be a guess."""
    return "set" if is_set else "hidden from kAI" if inside() else missing
