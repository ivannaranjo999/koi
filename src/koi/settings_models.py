"""The generated `models.*` settings: learning, routing, effort and the model names of each agent tool.

`build` gets the `Setting` class passed in, so this module never imports settings.py."""

from __future__ import annotations

from koi import effort as effort_mod, executors, quality_bias
from koi.config_models import TIERS, LearningConfig
from koi.role_defaults import ROLES, _default_routing

_LEARNING: dict[str, tuple] = {
    "enabled": ("bool", "models", "learn from past runs which model is good enough per kind of work", {}),
    "max_worse": ("float", "models", "a cheaper model may score this far below the best one (success rate)",
                  {"min": 0, "max": 1}),
    "min_samples": ("int", "models", "judged runs a model needs before the history counts", {"min": 1}),
    "explore_rate": ("float", "models", "chance to try one tier below the default (never on sensitive "
                     "tickets; of the work `models.quality_bias` lifts only the first build of a medium ticket)",
                     {"min": 0, "max": 1}),
    "half_life_days": ("float", "models", "older runs count half as much every this many days", {"min": 0.1}),
    "damage_weight": ("float", "models", "how much damage (reverts, later bugs, deleted tests) lowers a good run (0 = ignore)",
                      {"min": 0, "max": 1}),
}


def default_of(s, bias: str):
    """The built-in default of a setting when `models.quality_bias` is `bias` (it moves some routing defaults)."""
    if s.family != "models.routing.<role>.<complexity>" or bias not in quality_bias.BIASES:
        return s.default
    _, _, role, size = s.key.split(".")
    return quality_bias.apply_routing(_default_routing(), bias)[role][size]


def build(setting) -> list:
    """The settings, made with `setting` (the Setting dataclass), in the order `koi get config -a` shows them."""
    out = []
    defaults = LearningConfig()
    for name, (typ, group, help_, extra) in _LEARNING.items():
        out.append(setting(f"models.learning.{name}", "project", typ, getattr(defaults, name), help_, group, **extra))
    for tool in executors.project_names():
        if tool == executors.DEFAULT:
            continue  # Claude's names are models.small, models.medium and models.large
        for tier in TIERS:
            out.append(setting(f"models.tools.{tool}.{tier}", "project", "str", "",
                               "model this agent tool uses for the tier; empty = the tool's own default model "
                               "(codex: its own choice; local-ai: `local.model`)", "models",
                               family="models.tools.<tool>.<tier>"))
    routing = quality_bias.apply_routing(_default_routing(), quality_bias.DEFAULT)
    for role in ROLES:
        for complexity in TIERS:
            out.append(setting(f"models.routing.{role}.{complexity}", "project", "enum", routing[role][complexity],
                               "model tier this role uses for tickets of this complexity; unset, builder "
                               "and reviewer follow `models.quality_bias` (`balanced` also lifts sensitive medium builds); "
                               "a tier set here counts for sensitive tickets too, but never below medium", "models",
                               choices=TIERS, family="models.routing.<role>.<complexity>"))
    for role, row in effort_mod.default_table().items():
        for size, level in row.items():
            out.append(setting(f"models.effort.{role}.{size}", "project", "enum", level,
                               "how hard this role thinks on tickets of this complexity (`claude --effort`; other tools ignore it); "
                               "`default` passes nothing. `bug` exists for the builder and replaces the size for bug "
                               "tickets. Sensitive tickets and escalated runs never go below `default`", "models",
                               choices=effort_mod.LEVELS, family="models.effort.<role>.<complexity>"))
    return out
