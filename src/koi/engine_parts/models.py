"""Model choice of Engine: failures, floors, tiers, choose_model, exploration, tool."""

from __future__ import annotations

import random
from functools import cached_property
from pathlib import Path

from koi import damage_report, effort, escalation, executors, fix_rounds, fixed_values, local_ai, modelstats
from koi.board import Ticket
from koi.config_models import TIERS
from koi.config_models import shown
from koi.role_defaults import RoleConfig
from koi.workflow import Stage
from koi.engine_parts.common import BUILD_ROLES


def stage_plan(cfg, stage: Stage, tool: str, plan: tuple[str, str, bool], local_model: str) -> tuple[str, str, bool]:
    """(model, reason, escalated) of a run in this stage: `plan`, unless the stage or `local:` says otherwise.
    `tool`: the stage's executor ("command" has no models and keeps the tier names of the default tool)."""
    model, why, escalated = plan
    if stage.model != "auto" and stage.model in TIERS:
        model, why, escalated = cfg.models.model(stage.model, plan_tool(tool)), f"fixed by stage {stage.id}", False
    if tool == local_ai.TOOL and model not in cfg.models.tools.get(tool, {}).values():
        # the server has its own model names: Claude's mean nothing there
        model, why, escalated = local_model, "local-ai: local.model", False
    return model, why, escalated


def stage_tool(cfg, stage: Stage) -> str:
    """The executor a stage's runs use: the stage's `tool`, else the project's; UnknownExecutorError for a
    name no executor has."""
    tool = stage.tool or cfg.tool
    try:
        executors.get(tool)
    except executors.UnknownExecutorError as e:
        raise executors.UnknownExecutorError(f"cannot run stage {stage.id}: {e}") from None
    return tool


def plan_tool(tool: str) -> str:
    """The tool a run's model is chosen for: a command has no models, its row keeps the default tool's tier name."""
    return executors.DEFAULT if tool == "command" else tool


class ModelsMixin:
    def _role_cfg(self, role: str) -> RoleConfig:
        """Settings of a role; a custom role without a `roles:` entry gets the defaults."""
        return self.cfg.roles.setdefault(role, RoleConfig())

    def _failures(self, t: Ticket, role: str) -> int:
        return sum(self._failure_parts(t, role))

    @staticmethod
    def _failure_parts(t: Ticket, role: str) -> tuple[int, int, int]:
        """(rejections, failed attempts, re-plans) that count for `role`. Merge conflicts never do."""
        return (int(t.meta.get("bounces") or 0) if role in BUILD_ROLES else 0,
                int(t.meta.get("attempts") or 0),
                int(t.meta.get("replans") or 0) if role == "builder" else 0)  # it re-plans

    def _repeats(self, t: Ticket, role: str) -> bool:
        """The stage runs again: after a failure, out of turns, an outage, or (build roles) for a rebase."""
        return bool(self._failures(t, role) or t.meta.get("continuations") or (role in BUILD_ROLES and (
            t.meta.get("conflicts") or self.store.get(f"conflict_races:{t.id}"))) or self._after_outage(t, role))

    def _after_outage(self, t: Ticket, role: str) -> bool:
        """The last run of the stage ended on an outage of the AI service: the next one keeps its model."""
        last = next((r for r in self.store.runs(t.id) if r["role"] == role and r["status"] != "running"), None)
        return bool(last and last["outcome"] == "outage")

    def _complexity(self, t: Ticket) -> str:
        complexity = str(t.meta.get("complexity") or fixed_values.DEFAULT_COMPLEXITY)
        return complexity if complexity in TIERS else fixed_values.DEFAULT_COMPLEXITY

    def _floor(self, t: Ticket, role: str) -> int | None:
        """The kept tier floor of `role` on this ticket (`min_tiers[role]`; the old single `min_tier` counts for the current role)."""
        floors = t.meta.get("min_tiers")
        kept = floors.get(role) if isinstance(floors, dict) else None
        if kept not in TIERS and role in BUILD_ROLES:
            kept = t.meta.get("min_tier")
        return TIERS.index(kept) if kept in TIERS else None

    def _tier_index(self, t: Ticket, role: str, extra: int = 0, base: int | None = None,
                    failures: bool = True, floor: bool = True) -> int:
        """Tier for a role: routing by complexity -> risk floor -> one up per `ESCALATE_AFTER` failures -> kept floor.

        `extra` counts failures the ticket does not record (the resolver's failed tries). `base` replaces the
        routing tier (a learned choice, see choose_model). `failures=False`/`floor=False` leave that escalation out."""
        m = self.cfg.models
        if base is None:
            base = m.start_tier(role, self._complexity(t), str(t.meta.get("risk") or "normal"))
        tier = base
        if t.meta.get("risk") == "sensitive":
            tier = max(tier, TIERS.index("medium"))
        if failures:
            nfail = self._failures(t, role)
            docs = min(int(t.meta.get("docs_bounces") or 0), nfail) if role in BUILD_ROLES else 0
            step = fixed_values.ESCALATE_AFTER
            # the resolver's own retry (extra) always steps up one tier, as documented for conflicts
            plain_step = (nfail - docs) // step
            # a stage always escalates at least once before it uses up its attempts
            attempts = int(t.meta.get("attempts") or 0)
            last_chance = attempts >= 1 and attempts >= fixed_values.MAX_ATTEMPTS - 1
            code_tier = tier + (max(plain_step, 1) if last_chance else plain_step)
            # docs-only bounces count too, but never lift the tier above medium
            docs_tier = min(tier + nfail // step, max(tier, TIERS.index("medium")))
            tier = min(max(code_tier, docs_tier) + extra, len(TIERS) - 1)
        kept = self._floor(t, role) if floor else None
        if kept is not None:
            tier = max(tier, kept)
        return tier

    def _plain_steps(self, t: Ticket, role: str) -> int:
        """Tiers the ordinary failure count alone would add (without the last-attempt rule)."""
        nfail = self._failures(t, role)
        docs = min(int(t.meta.get("docs_bounces") or 0), nfail) if role in BUILD_ROLES else 0
        step = fixed_values.ESCALATE_AFTER
        return (nfail - docs) // step

    def choose_model(self, t: Ticket, role: str) -> tuple[str, str]:
        """(model, reason). A fixed ticket or role model wins; else default routing, refined by what the
        run history says is good enough (modelstats). Escalation and the kept floor lift it; the reason says which."""
        model, reason, _ = self._model_plan(t, role, self._tool(self._stage(t, role)))
        return model, reason

    def _run_plan(self, t: Ticket, role: str, stage: Stage, tool: str, local_model: str) -> tuple[str, str, bool]:
        """(model, reason, escalated) a run of `role` in this stage starts with."""
        return stage_plan(self.cfg, stage, tool, self._model_plan(t, role, plan_tool(tool)), local_model)

    def _model_plan(self, t: Ticket, role: str, tool: str = executors.DEFAULT) -> tuple[str, str, bool]:
        """(model of `tool`, reason, escalated); "" = the tool's own default model.

        `escalated` = the tier is above what routing/learning alone would pick, because of this stage's
        failures or a kept floor; such runs never teach modelstats."""
        fixed = str(t.meta.get("model") or "auto")
        if fixed != "auto":
            return self.cfg.models.fixed(fixed, tool), "fixed by ticket", False
        if self._role_cfg(role).model != "auto":
            return self.cfg.models.fixed(self._role_cfg(role).model, tool), f"fixed by {role} config", False
        normal = self._normal_plan(t, role, tool)
        return self._small_fix(t, role, tool, normal[0]) or normal

    def _small_fix(self, t: Ticket, role: str, tool: str, normal: str) -> tuple[str, str, bool] | None:
        """The plan of a fix round with only small findings: the medium tier, when the normal model is above it."""
        names = self.cfg.models.names(tool)
        medium = names[TIERS.index("medium")]
        if not medium or not normal or normal not in names or names.index(normal) <= TIERS.index("medium"):
            return None
        fix = fix_rounds.applies(self.store, t, role, self._floor(t, role))
        return (medium, fix_rounds.reason(fix, medium, normal), False) if fix else None

    def _normal_plan(self, t: Ticket, role: str, tool: str) -> tuple[str, str, bool]:
        """`_model_plan` by routing, learning, escalation and the kept floor, without fixed models and small fixes."""
        m = self.cfg.models
        names = m.names(tool)
        label = [shown(x, tool) for x in names]
        complexity = self._complexity(t)
        risk = str(t.meta.get("risk") or "normal")
        plain = self._tier_index(t, role, failures=False, floor=False)  # routing + risk floor
        default = self._tier_index(t, role)
        failures = self._failures(t, role)
        lift = m.lifted(role, complexity, risk)  # models.quality_bias: learning never goes below the routed tier
        try_lower = lift and self._first_normal_build(t, role, complexity, risk)  # the one exception: a small share
        note = f" (quality_bias {m.quality_bias})" if lift else ""
        pick, pick_reason = plain, f"default routing: {role} {complexity}/{risk} → {label[plain]}{note}"
        choice = held = origin = None
        if not m.can_learn(tool):
            pick_reason += f" (learning off: {tool} tiers share one model)"
        elif modelstats.learns(role):
            try:
                if self._repeats(t, role):
                    origin = escalation.origin(self.store, t, role, tool, complexity, risk,
                                               over_replans=role == "builder")
                table = modelstats.scores(self.store, harm=self._harm())
                roll = self._explore_roll()
                stuck = modelstats.out_of_turns(self.store)
                choice = modelstats.choose(table, tool, role, complexity, risk, names, default, roll, failures, stuck=stuck,
                                           no_lower=lift, explore_lifted=try_lower)
                base_choice = modelstats.choose(table, tool, role, complexity, risk, names, plain, roll, 0, stuck=stuck,
                                                no_lower=lift)
            except Exception as e:  # learning must never stop a run from starting
                self._learning_error(f"model learning failed: {e}", t.id)
                choice = base_choice = origin = None
            if origin is not None or (failures and choice is not None and choice.tier < plain):
                choice = base_choice = None  # a retry keeps what the stage started with, no new pick
            if origin and origin["model"] in names and escalation.is_learned(origin["model_reason"]):
                held = names.index(origin["model"])
            if held is not None and held < plain and (lift or risk == "sensitive"):
                held = None  # this work now belongs on the routed tier
            if held is not None:
                pick = held
                pick_reason = self._kept_reason(t, role, label[held], origin["id"])
            if base_choice is not None and base_choice.kind != "explore":
                pick = self._tier_index(t, role, base=base_choice.tier, failures=False, floor=False)
                pick_reason = base_choice.reason
        tier = default if held is None else self._tier_index(t, role, base=held)
        if choice is not None:
            tier = self._tier_index(t, role, base=choice.tier)
            if failures or risk == "sensitive":
                tier = max(tier, default)
            if choice.kind == "explore" and tier != choice.tier:
                tier = default
        if tier > pick and (names[tier] or names[pick]):  # no names at all: every tier is the same model
            lower = label[pick]
            if failures and self._tier_index(t, role, base=held, floor=False) > pick:
                why = escalation.cause(self.store, t, *self._failure_parts(t, role))
                if self._plain_steps(t, role) == 0:
                    why += "; the last allowed attempt runs one tier up"
                return names[tier], f"escalated: {lower} → {label[tier]} after {why}", True
            fw = (t.meta.get("floor_why") or {}).get(role) if isinstance(t.meta.get("floor_why"), dict) else None
            kept_why = fw or f"model-quality failures of this {role} stage"
            return (names[tier],
                    f"escalated: {lower} → {label[tier]}, kept floor"
                    + (f" ({kept_why})" if fw else f" after a re-plan ({kept_why})"), True)
        if choice is not None and tier == choice.tier:
            return names[tier], choice.reason, False
        if tier == pick or not names[tier]:
            return names[tier], pick_reason, False
        return names[tier], f"default routing: {role} {complexity}/{risk} → {label[tier]}{note}", False

    def _first_normal_build(self, t: Ticket, role: str, complexity: str, risk: str) -> bool:
        """Lifted work that may explore the tier below: the first build of a medium ticket of normal risk. A retry or a
        new plan resets the counts of the ticket, so its earlier runs are asked too."""
        return (role == "builder" and complexity == "medium" and risk == "normal" and not self._repeats(t, role)
                and self._floor(t, role) is None and not fix_rounds.worked(self.store, t.id))

    def _kept_reason(self, t: Ticket, role: str, model: str, run: int) -> str:
        why = escalation.cause(self.store, t, *self._failure_parts(t, role))
        if not why:
            again = "an outage of the AI service" if self._after_outage(t, role) else "a rebase or a continued run"
            return f"kept on {model} as in run {run}: {again} does not change the model"
        return f"kept on {model} as in run {run} after {why}; it moves up after {fixed_values.ESCALATE_AFTER} failures"

    def model_for(self, t: Ticket, role: str) -> str:
        """Pick the lightest model that fits (see _tier_index, choose_model)."""
        return self.choose_model(t, role)[0]

    def _harm(self) -> dict[int, float]:
        """Damage per run; an error there leaves the plain success rate in charge."""
        try:
            return damage_report.harm(self.cfg, self.store, self.board.tickets())
        except Exception as e:  # noqa: BLE001
            self._learning_error(f"could not read the damage of past runs: {e}")
            return {}

    def _learning_error(self, text: str, tid: str | None = None) -> None:
        self.store.event("learning_error", text, tid)

    def _effort(self, t: Ticket, role: str, tool: str, escalated: bool = False) -> str | None:
        """Thinking effort of a run (see koi.effort); None when the tool has no such levels."""
        if not getattr(executors.get(tool), "effort", False):
            return None
        return effort.pick(role, self._complexity(t), bug=t.kind == "bug",
                           sensitive=t.meta.get("risk") == "sensitive", escalated=escalated)

    def _explore_roll(self) -> float:
        return random.random()

    def _tool(self, stage: Stage) -> str:
        """`stage_tool`; raised before any run record is written (try_start sends the ticket to needs_human)."""
        return stage_tool(self.cfg, stage)


class FirstRun(ModelsMixin):
    """The engine's own model choice for a ticket nobody worked on yet, for views: it writes nothing and never explores."""

    def __init__(self, cfg, store, board) -> None:
        self.cfg, self.store, self.board = cfg, store, board

    def plan(self, role: str, stage: Stage, complexity: str) -> tuple[str, str]:
        """(model, reason) of a first run of `role` on a ticket of this size and normal risk."""
        tool = stage_tool(self.cfg, stage)
        t = Ticket(Path(), {"id": "-", "complexity": complexity, "risk": "normal"}, "")  # no run has this id
        return self._run_plan(t, role, stage, tool, local_ai.run_settings(self.cfg, tool)[0])[:2]

    @cached_property
    def _damage(self) -> dict[int, float]:
        return super()._harm()

    def _harm(self) -> dict[int, float]:
        return self._damage  # the same for every size and stage

    def _explore_roll(self) -> float:
        return 1.0

    def _learning_error(self, text: str, tid: str | None = None) -> None:
        """A view writes no events."""
