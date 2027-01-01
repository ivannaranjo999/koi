"""The generated `models.*` settings: the model names of each agent tool.

`build` gets the `Setting` class passed in, so this module never imports settings.py."""

from __future__ import annotations

from koi import executors
from koi.config_models import TIERS


def build(setting) -> list:
    """The settings, made with `setting` (the Setting dataclass), in the order `koi get config -a` shows them."""
    out = []
    for tool in executors.project_names():
        if tool == executors.DEFAULT:
            continue  # Claude's names are models.small, models.medium and models.large
        for tier in TIERS:
            out.append(setting(f"models.tools.{tool}.{tier}", "project", "str", "",
                               "model this agent tool uses for the tier; empty = the tool's own default model "
                               "(codex: its own choice; local-ai: `local.model`)", "models",
                               family="models.tools.<tool>.<tier>"))
    return out
