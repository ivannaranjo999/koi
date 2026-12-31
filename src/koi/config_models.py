"""The `models:` section: tiers, the model names of each agent tool, routing and learning.

koi picks a tier (small, medium, large) for a run; `ModelsConfig.model(tier, tool)` turns it into a name for the
tool that runs it. `models.small|medium|large` are Claude's names, `models.tools.<tool>.<tier>` those of other tools.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from koi import effort as effort_mod, executors, quality_bias as bias_mod
from koi.config_build import build
from koi.executors.codex import is_claude_name
from koi.role_defaults import _default_routing

TIERS = ("small", "medium", "large")


def shown(model: str, tool: str) -> str:
    """How a run's model is recorded and displayed: its name, or `<tool> default` when koi passes none."""
    return model or f"{tool} default"


@dataclass
class LearningConfig:
    """Pick the cheapest good-enough model from the `runs` history (see modelstats.py)."""
    enabled: bool = True
    max_worse: float = 0.10  # a cheaper model may score this far below the best one
    min_samples: int = 5  # judged runs a model needs before it counts
    explore_rate: float = 0.1  # chance to try one tier below the default (never on sensitive tickets, see modelstats.choose)
    half_life_days: float = 30  # older runs weigh less
    damage_weight: float = 1.0  # how much damage (reverts, later bugs, deleted tests) lowers a good run (0 = ignore)


@dataclass
class ModelsConfig:
    small: str = "haiku"  # small, medium, large: the Claude models
    medium: str = "sonnet"
    large: str = "opus"
    default_complexity: str = "medium"  # for tickets no agent has rated
    escalate: bool = True  # failed attempts or rejections move the next run up a tier
    escalate_after: int = 2  # failures per tier step (1 = one tier up per failure)
    quality_bias: str = bias_mod.DEFAULT  # cost | balanced | quality, see koi.quality_bias
    # role -> size -> tier, with the bias applied; `sensitive_routing` is the table of sensitive tickets, `cost_routing`
    # the one without the bias (quality_bias: cost). Read them through `start_tier`
    routing: dict[str, dict[str, str]] = field(
        default_factory=lambda: bias_mod.apply_routing(_default_routing(), bias_mod.DEFAULT))
    sensitive_routing: dict[str, dict[str, str]] = field(
        default_factory=lambda: bias_mod.apply_routing(_default_routing(), bias_mod.DEFAULT, bias_mod.SENSITIVE),
        init=False, repr=False)
    cost_routing: dict[str, dict[str, str]] = field(default_factory=_default_routing, init=False, repr=False)
    learning: LearningConfig = field(default_factory=LearningConfig)
    effort: dict[str, dict[str, str]] = field(default_factory=effort_mod.default_table)  # thinking effort, see koi.effort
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

    def _cell(self, role: str, complexity: str, risk: str, bias: bool = True) -> str:
        table = self.cost_routing if not bias else self.sensitive_routing if risk == bias_mod.SENSITIVE else self.routing
        return table.get(role, {}).get(complexity, "medium")

    def start_tier(self, role: str, complexity: str, risk: str, bias: bool = True) -> int:
        """Index into TIERS a run of this kind of work starts on, before learning and failures; a sensitive ticket never
        starts below the medium tier. `bias=False`: with `quality_bias: cost`."""
        tier = TIERS.index(self._cell(role, complexity, risk, bias))
        return max(tier, TIERS.index("medium")) if risk == bias_mod.SENSITIVE else tier

    def lifted(self, role: str, complexity: str, risk: str) -> bool:
        """The bias keeps this kind of work on the strongest tier, so learning never goes below it. A cell the user
        routed to another tier is not lifted: `models.routing` wins over the bias."""
        return (bias_mod.lifted(self.quality_bias, role, complexity, risk)
                and self._cell(role, complexity, risk) == bias_mod.STRONGEST)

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
    cost_routing = _default_routing()
    routing = bias_mod.apply_routing(cost_routing, bias)
    sensitive_routing = bias_mod.apply_routing(cost_routing, bias, bias_mod.SENSITIVE)
    for role, table in (data.pop("routing", None) or {}).items():
        for t in (cost_routing, routing, sensitive_routing):  # the user's own cells win over the bias
            t.setdefault(role, {}).update(table or {})
    learning = build(LearningConfig, dict(data.pop("learning", None) or {}))
    tools = build_tools(data.pop("tools", None))
    effort = effort_mod.build(data.pop("effort", None))
    m = build(ModelsConfig, data)
    m.effort = effort
    m.tools = tools
    m.routing = routing
    m.sensitive_routing = sensitive_routing
    m.cost_routing = cost_routing
    m.learning = learning
    for name in ("max_worse", "explore_rate", "damage_weight"):
        v = getattr(learning, name)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
            raise ValueError(f"models.learning.{name} must be a number between 0 and 1")
    if isinstance(learning.min_samples, bool) or not isinstance(learning.min_samples, int) or learning.min_samples < 1:
        raise ValueError("models.learning.min_samples must be an integer >= 1")
    if isinstance(learning.half_life_days, bool) or not isinstance(learning.half_life_days, (int, float)) \
            or learning.half_life_days <= 0:
        raise ValueError("models.learning.half_life_days must be a number > 0")
    if not isinstance(learning.enabled, bool):
        raise ValueError("models.learning.enabled must be true or false")
    for role, table in routing.items():
        for complexity, tier in table.items():
            if complexity not in TIERS or tier not in TIERS:
                raise ValueError(f"models.routing.{role}: use tiers {', '.join(TIERS)}")
    if not isinstance(m.escalate_after, int) or isinstance(m.escalate_after, bool) or m.escalate_after < 1:
        raise ValueError("models.escalate_after must be an integer >= 1")
    if m.default_complexity not in TIERS:
        raise ValueError(f"models.default_complexity must be one of {', '.join(TIERS)}")
    return m
