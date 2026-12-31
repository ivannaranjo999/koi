"""The `models:` section: tiers, the model names of each agent tool, routing and learning.

koi picks a tier (small, medium, large) for a run; `ModelsConfig.model(tier, tool)` turns it into a name for the
tool that runs it. `models.small|medium|large` are Claude's names, `models.tools.<tool>.<tier>` those of other tools.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from koi import executors, quality_bias as bias_mod, role_defaults
from koi.config_build import build
from koi.executors.codex import is_claude_name

TIERS = ("small", "medium", "large")


def shown(model: str, tool: str) -> str:
    """How a run's model is recorded and displayed: its name, or `<tool> default` when koi passes none."""
    return model or f"{tool} default"


@dataclass
class ModelsConfig:
    small: str = "haiku"  # small, medium, large: the Claude models
    medium: str = "sonnet"
    large: str = "opus"
    quality_bias: str = bias_mod.DEFAULT  # cost | balanced | quality, see koi.quality_bias
    tools: dict[str, dict[str, str]] = field(default_factory=dict)  # names per agent tool: {codex: {small: ..}}

    def model(self, tier: str, tool: str = executors.DEFAULT) -> str:
        """The model of a tier for `tool`; "" = koi has no name for it, so the tool uses its own default model.

        `models.small|medium|large` belong to Claude. Before `models.tools` existed they were also the only way to
        name a Codex model, so a name there that is not Claude's still reaches a tool without a `models.tools` entry."""
        own = self.tools.get(tool) or {}
        if own.get(tier):
            return own[tier]
        name = getattr(self, tier)
        if tool == executors.DEFAULT:
            return name
        return "" if own or is_claude_name(name) else name

    def start_tier(self, role: str, complexity: str, risk: str, bias: bool = True) -> int:
        """Index into TIERS a run of this kind of work starts on, before learning and failures: the built-in table
        (`role_defaults`) with `quality_bias` on top; a sensitive ticket never starts below the medium tier.
        `bias=False`: with `quality_bias: cost`."""
        if bias and self.lifted(role, complexity, risk):
            return TIERS.index(bias_mod.STRONGEST)
        tier = TIERS.index(role_defaults._default_routing().get(role, {}).get(complexity, "medium"))
        return max(tier, TIERS.index("medium")) if risk == bias_mod.SENSITIVE else tier

    def lifted(self, role: str, complexity: str, risk: str) -> bool:
        """The bias keeps this kind of work on the strongest tier, so learning never goes below it."""
        return bias_mod.lifted(self.quality_bias, role, complexity, risk)

    def names(self, tool: str = executors.DEFAULT) -> list[str]:
        """The tool's model of each tier, in TIERS order."""
        return [self.model(tier, tool) for tier in TIERS]

    def fixed(self, name: str, tool: str = executors.DEFAULT) -> str:
        """A model fixed by a ticket, role or stage: a tier name means that tier's model of `tool`, else as written."""
        return self.model(name, tool) if name in TIERS else name

    def can_learn(self, tool: str = executors.DEFAULT) -> bool:
        """Learning compares the three tiers, so it needs three different named models."""
        names = self.names(tool)
        return all(names) and len(set(names)) == len(TIERS)


def build_tools(raw: Any) -> dict[str, dict[str, str]]:
    """`models.tools: {codex: {small: .., medium: .., large: ..}}`; an empty or missing name = the tool's default."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("models.tools must be a mapping of tool name to its small, medium and large model")
    known = executors.project_names()
    out: dict[str, dict[str, str]] = {}
    for tool, table in raw.items():
        if tool not in known:
            raise ValueError(f"models.tools: unknown tool {tool!r}; known: {', '.join(known)}")
        if table is None:
            continue
        if not isinstance(table, dict):
            raise ValueError(f"models.tools.{tool} must be a mapping with {', '.join(TIERS)}")
        for tier, name in table.items():
            if tier not in TIERS:
                raise ValueError(f"models.tools.{tool}: unknown tier {tier!r}; use {', '.join(TIERS)}")
            if not isinstance(name, str):
                raise ValueError(f"models.tools.{tool}.{tier} must be a model name in text (got {name!r})")
        names = {tier: name.strip() for tier, name in table.items() if name.strip()}
        if names:
            out[tool] = names
    return out


def _build_models(data: dict[str, Any] | None) -> ModelsConfig:
    data = dict(data or {})
    bias = data.get("quality_bias", bias_mod.DEFAULT)
    if bias not in bias_mod.BIASES:
        raise ValueError(f"models.quality_bias must be one of {', '.join(bias_mod.BIASES)} (got {bias!r})")
    tools = build_tools(data.pop("tools", None))
    m = build(ModelsConfig, data)
    m.tools = tools
    return m
