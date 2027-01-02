"""The card of a role (`koi get role NAME`, and the head of `koi describe role NAME`): source, stages, model,
skills and whether it differs from the built-in. Stages, skills and models come from the code the engine starts
runs with, so the card cannot tell something else than a run does."""
from __future__ import annotations

from pathlib import Path

from koi import (arch_review, damage_report, local_ai, modelstats, prompts,
                 skill_users, skills, textfmt, ui_work)
from koi.config_models import TIERS, shown
from koi.role_defaults import RoleConfig
from koi.engine_parts.models import plan_tool, stage_plan, stage_tool
from koi.workflow import Stage

# Roles koi starts outside the stages of a workflow.
OUTSIDE = {"resolver": "no stage; koi runs it for a merge conflict",
           arch_review.ROLE: "no stage; koi runs it for the weekly architecture review"}


def render(args, role: str, path: Path) -> str:
    """`path`: the project's file for this role, whether it exists or not."""
    from koi import cli

    kind = prompts.role_kind(role, path.parent)
    rows = [("Role", role), ("Source", f"{kind} ({path})" if path.is_file() else kind),
            ("Differs", _differs(role, path))]
    try:
        cfg = cli._cfg(args)
        rows += _runs(cfg, *cli._stores(cfg), role)
    except ValueError as e:
        rows.append(("Used in", f"not known, the settings do not load: {e}"))
    return textfmt.kv(rows)


def _differs(role: str, path: Path) -> str:
    builtin = prompts.builtin_text(role)
    if builtin is None:
        return "custom role, there is no built-in"
    if not path.is_file():
        return "no, the built-in is in use"
    return "no, the project's file is the same as the built-in" if path.read_text() == builtin else "yes, from the built-in"


def _runs(cfg, store, board, role: str) -> list[tuple[str, object]]:
    """The Used in, Model and Skills rows."""
    stages = skill_users.stages_of_roles(cfg.workflow).get(role) or {}
    added = [(s.id, s.roles[0]) for s in cfg.workflow.stages if role in s.roles[1:]]
    used = list(stages) + [f"{sid} (added to the prompt of the {first} run)" for sid, first in added]
    rows: list[tuple[str, object]] = [("Used in", ", ".join(used) or OUTSIDE.get(role, "no stage of this project's workflow"))]
    if added and not stages:
        who = ", ".join(dict.fromkeys(first for _, first in added))
        return rows + [("Model", f"that of the {who} run"), ("Skills", f"those of the {who} run")]
    runs = stages or {"": Stage(id="")}
    rows.append(("Model", _per_stage(_models(cfg, store, board, role, runs))))
    given = _per_stage({sid: ", ".join(skills.for_stage(cfg, stage, role)) or "none" for sid, stage in runs.items()})
    if ui_work.gives_guide(role):
        given[-1] += f"; UI tickets also get {ui_work.GUIDE}"
    return rows + [("Skills", given)]


def _per_stage(texts: dict[str, str]) -> list[str]:
    """One line when every stage says the same, else one per stage."""
    if len(set(texts.values())) == 1:
        return [next(iter(texts.values()))]
    return [f"{sid}: {text}" for sid, text in texts.items()]


def _models(cfg, store, board, role: str, runs: dict[str, Stage]) -> dict[str, str]:
    """stage -> the model a first run of normal risk gets now, by ticket complexity."""
    cfg.roles.setdefault(role, RoleConfig())  # as the engine does for a custom role
    table = modelstats.scores(store, harm=damage_report.harm(cfg, store, board.tickets()))
    stuck = modelstats.out_of_turns(store)
    out = {}
    for sid, stage in runs.items():
        tool = stage_tool(cfg, stage)
        local = local_ai.run_settings(cfg, tool)[0]
        picks: dict[str, list[str]] = {}
        for size in TIERS:
            model, why = modelstats.pick_now(table, stuck, cfg, plan_tool(tool), role, size, "normal")
            model, why, _ = stage_plan(cfg, stage, tool, (model, why, False), local)
            picks.setdefault(shown(model, tool), []).append(size)
        if len(picks) == 1:
            fixed = why if why.startswith(("fixed by", "local-ai")) else ""
            out[sid] = f"{next(iter(picks))} ({fixed or 'tickets of every size'})"
        else:
            out[sid] = ", ".join(f"{' and '.join(sizes)}: {model}" for model, sizes in picks.items()) + " (by ticket size, normal risk)"
    return out
