"""Prompts for agent runs.

The system prompt (common rules + role file) is identical on every run of a role, so it caches well.
Everything that varies (ticket, paths) goes in the user prompt.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE_ROLES = Path(__file__).resolve().parent / "roles"


def _role_file(name: str, override_dir: Path | None) -> str:
    if override_dir and (override_dir / f"{name}.md").exists():
        return (override_dir / f"{name}.md").read_text()
    return (PACKAGE_ROLES / f"{name}.md").read_text()


def system_prompt(role: str, override_dir: Path | None = None) -> str:
    return _role_file("_common", override_dir).rstrip() + "\n\n" + _role_file(role, override_dir)


def user_prompt(role: str, ticket_id: str, root: str, handoffs: list[str], has_summary: bool,
                branch: str | None, has_diff: bool, has_brain: bool = False,
                brain_missing: bool = False, has_staged_brain: bool = False,
                rules_files: list[str] | None = None) -> str:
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
    if role == "planner":
        lines.append(f"- {root}/out/tickets/*.md (only if you split the work)")
        lines.append(f"- {root}/out/project-summary.md (only if it is missing or out of date)")
    return "\n".join(lines) + "\n"
