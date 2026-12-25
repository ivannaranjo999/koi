"""What every fake agent CLI of koi's end-to-end tests shares: the calls it refuses and the work of each role.

Stdlib only, no account, never touches the network. The CLIs (`fake_codex/codex`, `fake_claude/claude`) own their
arguments, their record of the call and their output stream; a copy of one needs this file next to it.
"""

import json
import os
import sys
from pathlib import Path

CLAUDE_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")


def die(who, message):
    print(f"{who}: {message}", file=sys.stderr)
    sys.exit(2)


def option(argv, name):
    if name not in argv[:-1]:
        return None
    return argv[argv.index(name) + 1]


def emit(event):
    print(json.dumps(event), flush=True)


def claude_secrets():
    """Names (never values) of the Claude credentials in this process's environment."""
    return sorted(n for n in CLAUDE_SECRETS if n in os.environ)


def play_role(who, out, repo):
    """Leave behind what a successful run of KOI_ROLE leaves: handoff.md, result.json and for coding roles a change
    with its proof (koi commits what a run leaves in the repository)."""
    ticket, role = os.environ.get("KOI_TICKET", "T-000"), os.environ.get("KOI_ROLE", "programmer")
    result = {"status": "success", "summary": who}
    if role == "planner":
        result["next_role"] = "programmer"
    elif role == "reviewer":
        result["verdict"] = "approve"
    elif role == "tester":
        result["verdict"] = "pass"
    else:
        Path(repo, "feature.py").write_text("print('hi')\n")
        proof = Path(out, "proof")
        proof.mkdir(exist_ok=True)
        (proof / "run.txt").write_text("$ python3 feature.py\nhi\n")
    Path(out, "handoff.md").write_text(f"# {ticket} · {role}\n{who}\n")
    Path(out, "result.json").write_text(json.dumps(result))
