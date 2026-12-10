"""Prompts for agent runs.

The system prompt (common rules + role file) is identical on every run of a role, so it caches well.
Everything that varies (ticket, paths) goes in the user prompt.
"""

from __future__ import annotations

import math
from pathlib import Path

PACKAGE_ROLES = Path(__file__).resolve().parent / "roles"


def _role_file(name: str, override_dir: Path | None) -> str:
    if override_dir and (override_dir / f"{name}.md").exists():
        return (override_dir / f"{name}.md").read_text()
    return (PACKAGE_ROLES / f"{name}.md").read_text()


# Roles whose file is the whole system prompt (no `_common.md`: no tickets, documentation or brain duties).
STANDALONE_ROLES = ("resolver",)


def system_prompt(role: str, override_dir: Path | None = None) -> str:
    if role in STANDALONE_ROLES:
        return _role_file(role, override_dir)
    return _role_file("_common", override_dir).rstrip() + "\n\n" + _role_file(role, override_dir)


def resolver_prompt(ticket_id: str, root: str, files: list[str], verify_command: str | None) -> str:
    """User prompt for the merge-conflict resolver (its context is only ctx/conflicts.md and ctx/tickets.md)."""
    lines = [f"Your job: act as koi's merge-conflict **resolver** for ticket {ticket_id}.", "",
             "Context (read these first, nothing else is provided):",
             f"- Conflict hunks with the lines around them: {root}/ctx/conflicts.md",
             f"- Goals and acceptance criteria of the tickets on both sides: {root}/ctx/tickets.md", "",
             f"Your working directory is the git repository at {root}/repo, in the middle of a merge. "
             "Conflicted files:"]
    lines += [f"- {f}" for f in files]
    lines.append("")
    if verify_command:
        lines.append(f"Verify command (run it after resolving; it must pass): `{verify_command}`")
    else:
        lines.append("This project has no verify command: check your resolution by reading it carefully.")
    lines += ["", "When you are done, write these files:", f"- {root}/out/handoff.md", f"- {root}/out/result.json"]
    return "\n".join(lines) + "\n"


def user_prompt(role: str, ticket_id: str, root: str, handoffs: list[str], has_summary: bool,
                branch: str | None, has_diff: bool, has_brain: bool = False,
                brain_missing: bool = False, has_staged_brain: bool = False,
                rules_files: list[str] | None = None, max_turns: int | None = None) -> str:
    lines = [f"Your job: act as the koi **{role}** for ticket {ticket_id}.", "", "Context (read these first):"]
    lines.append(f"- Ticket: {root}/ctx/ticket.md")
    if has_summary:
        lines.append(f"- Project summary: {root}/ctx/project-summary.md")
    else:
        lines.append("- Project summary: none yet")
    if handoffs:
        lines.append("- Handoffs from earlier stages, oldest first:")
        lines += [f"  - {root}/ctx/handoffs/{name}" for name in handoffs]
    if has_brain:
        lines.append(f"- Project brain: read {root}/ctx/brain/ first; write new or changed notes to {root}/out/brain/")
    if has_staged_brain:
        lines.append("- Brain notes this ticket already changed (staged, applied after merge): "
                     f"{root}/ctx/brain-staged/")
    if brain_missing and role == "planner":
        lines.append("- This project has no brain yet (no Brief.md). Make the first new ticket \"Build the project brain\" "
                     "(see your role instructions).")
    if rules_files:
        lines.append("- Follow the project's rules in: " + ", ".join(rules_files))
    if has_diff:
        lines.append(f"- Diff to review: {root}/ctx/diff.patch")
    lines.append("")
    if branch:
        lines.append(f"Your working directory is the git repository at {root}/repo, on branch `{branch}`. "
                     "The base it started from is `origin/main`.")
    else:
        lines.append(f"Your working directory is the git repository at {root}/repo (base branch, read-only for you).")
    lines += [
        "",
        "When you are done, write these files:",
        f"- {root}/out/handoff.md",
        f"- {root}/out/result.json",
    ]
    if max_turns:
        stop = math.ceil(0.8 * max_turns)
        lines += ["", f"You have {max_turns} turns. At turn {stop} stop new work: commit what works, write "
                      "handoff.md (Done / Not done / next step) and result.json. If you run out of turns, a "
                      "fresh run continues from your handoff and commits."]
    if role == "planner":
        lines.append(f"- {root}/out/tickets/*.md (only if you split the work)")
        lines.append(f"- {root}/out/project-summary.md (only if it is missing or out of date)")
    return "\n".join(lines) + "\n"
