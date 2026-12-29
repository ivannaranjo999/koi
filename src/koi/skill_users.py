"""Who gets each skill: the role lists and stage overrides of a project, applied the way the engine starts runs.

A role list alone does not tell it: a stage can override it, and a workflow may never run that role (a list left over
for `programmer`, a role koi no longer has, reaches nobody). The design guide needs no list: see `koi.ui_work`."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

from koi import arch_review, config as config_mod, skills, ui_work
from koi.board import Ticket
from koi.engine_parts.common import role_for, run_stage
from koi.store import Store
from koi.workflow import CODING_ROLES, Workflow, reachable

RECENT_DAYS = 30
FAIR_RUNS = 10  # so many runs without one that opened the skill: it is not used


@dataclass
class Users:
    """What one project does with one skill."""
    gets: list[str] = field(default_factory=list)  # roles; `role (stage)` when only some of its stages give it
    roles: list[str] = field(default_factory=list)
    idle: list[str] = field(default_factory=list)  # roles that have it in their list, but no run of them gets it
    guide: bool | None = None  # only for the design guide: whether UI tickets get its text in the prompt


def stages_of_roles(wf: Workflow) -> dict[str, dict]:
    """role -> {stage id: the stage whose settings its run has}, for every run koi can start on a ticket."""
    out: dict[str, dict] = {}
    probes = [{"status": s, "role": r} for s in wf.ids if s in reachable(wf, [*wf.ids[:1], "planned"]) for r in CODING_ROLES]
    probes.append({"status": arch_review.first_stage(wf).id, "review": arch_review.MARK})
    for meta in probes:
        t = Ticket(Path(), meta, "")
        role = role_for(t, wf)
        if not role or role == "command":
            continue
        stage = run_stage(t, wf, role)
        if stage.tool != "command":
            out.setdefault(role, {})[meta["status"]] = stage
    return out


def of_project(cfg) -> dict[str, Users]:
    """skill -> who gets it in this project; always with the design guide."""
    runs = stages_of_roles(cfg.workflow)
    out = {ui_work.GUIDE: Users(guide=any(ui_work.gives_guide(cfg, role) for role in runs))}
    for role, stages in sorted(runs.items()):
        given: dict[str, list[str]] = {}
        for sid, stage in stages.items():
            for name in skills.for_stage(cfg, stage, role):
                given.setdefault(name, []).append(sid)
        for name, where in given.items():
            u = out.setdefault(name, Users())
            u.roles.append(role)
            u.gets.append(role if len(where) == len(stages) else f"{role} ({', '.join(where)})")
    for role, names in (cfg.skills.roles or {}).items():
        for name in names or []:
            u = out.setdefault(name, Users())
            if role not in u.roles:
                u.idle.append(role)
    return out


def projects(only: str | None) -> tuple[list, list[str]]:
    """(configs, problems) of all projects, or of `only`."""
    cfgs, bad = [], []
    for name in [only] if only else config_mod.projects():
        try:
            cfgs.append(config_mod.load(name, with_secrets=False))
        except Exception as e:  # noqa: BLE001 - one broken project file must not hide the others
            bad.append(f"project {name} is left out, its settings do not load: {e}")
    return cfgs, bad


def recent(cfgs: list, now: dt.datetime | None = None) -> dict[str, tuple[int, int, int]]:
    """skill -> (runs that got it, that opened it, not known) in the last RECENT_DAYS, over these projects."""
    since = ((now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=RECENT_DAYS)).isoformat()
    total: dict[str, tuple[int, int, int]] = {}
    for cfg in cfgs:
        if not cfg.db_path.is_file():
            continue
        store = Store(cfg.db_path)
        try:
            for name, counts in store.skill_counts(since).items():
                total[name] = tuple(a + b for a, b in zip(total.get(name, (0, 0, 0)), counts))  # type: ignore[assignment]
        finally:
            store.db.close()
    return total


def never_opened(cfg) -> dict[str, int]:
    """skill -> its recent runs, for skills this project still gives out and none of a fair number of runs opened."""
    out = {}
    counts = recent([cfg])
    for name, users in of_project(cfg).items():
        runs, opened, unknown = counts.get(name, (0, 0, 0))
        if users.gets and not users.guide and not opened and runs - unknown >= FAIR_RUNS:  # nobody has to open the guide
            out[name] = runs - unknown
    return out


def words(per_project: dict[str, list[str]]) -> str:
    """`uiux` when every project says the same, else `demo: uiux; shop: builder`."""
    lists = list(per_project.values())
    if not any(lists):
        return "-"
    if all(x == lists[0] for x in lists):
        return ", ".join(lists[0])
    return "; ".join(f"{p}: {', '.join(x)}" for p, x in per_project.items() if x)
