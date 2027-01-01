"""What agents are told about the project's own agent image: its language versions and the project tools built into it.

The one builder of these lines. A run of a small-changes project has them in its own section (`small_changes`), any
other run only when the image has project tools (`with_tools`), so the prompts of projects without tools stay byte for
byte. Only names, check commands and notes go into the user prompt, never into the system prompt.
"""
from __future__ import annotations

import json
import subprocess

from koi import project_image, project_tools, toolchain_recipes


def _versions(recipes: list[toolchain_recipes.Recipe]) -> str:
    if not recipes:
        return ""
    plain = toolchain_recipes.defaults(recipes)
    names = [f"`{r.language}` and `{r.command}` are {r.name}" if r in plain else f"`{r.command}` is {r.name}" for r in recipes]
    node = next((r for r in recipes if r.language == "node"), None)
    own = (f" `node` is the agent tools' own: run the project with `node{node.release}` and `npm{node.release}`, or put "
           f"`{node.folder}/bin` first in PATH for a command.") if node else ""
    return f"- Language versions in this image: {', '.join(names)}.{own}"


def _tools(cfg, run) -> str:
    """The tools the built image says it has (its label, made from its Dockerfile), not those the yaml declares: one
    that is declared and not built yet is not claimed. Only the note comes from the project's file."""
    label = project_image._label(cfg.runner.image, project_tools.CHECKS, run)
    try:
        checks = json.loads(label) if label else {}
    except ValueError:
        return ""
    if not isinstance(checks, dict) or not checks:
        return ""
    notes = {t.name: t.note for t in cfg.project_tools}
    lines = ["- Project tools installed in this image, each with the command that shows it works:"]
    for name, check in checks.items():
        note = notes.get(name)
        lines.append(f"  - {project_tools.shown(str(name))}: `{project_tools.shown(str(check))}`"
                     + (f". {project_tools.shown(note)}" if note else ""))
    return "\n".join(lines)


def _parts(cfg, run) -> tuple[str, str]:
    """(language versions, project tools) for a run in the project's own image; empty for any other run."""
    if cfg.runner.kind != "docker" or cfg.runner.image != project_image.tag(cfg.name):
        return "", ""
    versions = _versions(project_image.recipes_in(project_image.read(cfg.name)))
    return versions, _tools(cfg, run or subprocess.run)


def prompt_line(cfg, run=None) -> str:
    return "\n".join(part for part in _parts(cfg, run) if part)


def with_tools(cfg, run=None) -> str:
    """For a prompt without the small-changes section: "" unless the image has project tools."""
    versions, tools = _parts(cfg, run)
    return "\n".join(part for part in (versions, tools) if part) if tools else ""
