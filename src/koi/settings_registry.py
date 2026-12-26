"""The registry: every `Setting` by key, built once from the tables in settings_sections.py, and how to find one."""

from __future__ import annotations

import difflib
from dataclasses import replace

from koi import config as config_mod, deploy_config, executors, remote_data_config, settings_aliases, settings_models
from koi.settings_schema import Setting, _default
from koi.settings_sections import _GLOBAL, _ROLE_FIELDS, _SECRETS, _SECTIONS, LIVE_GLOBAL, RESTART_KEYS


def _live(s: Setting) -> Setting:
    if s.key in LIVE_GLOBAL or (s.scope == "project" and s.key not in RESTART_KEYS):
        return replace(s, restart=False)
    return s


def _build_registry() -> dict[str, Setting]:
    out: list[Setting] = []

    def add(key, scope, spec, default, family=""):
        typ, group, help_, extra = spec
        out.append(Setting(key=key, scope=scope, type=typ, default=default, help=help_, group=group,
                           family=family, **extra))

    for name, spec in _GLOBAL.items():
        add(name, "global", spec, _default(config_mod.GlobalConfig, name))
    add("kai.model", "global", ("str", "kai", "Claude model of the kAI assistant, e.g. opus or sonnet", {}),
        _default(config_mod.KaiConfig, "model"))
    out.append(Setting("project.enabled", "project", "bool", _default(config_mod.Config, "enabled"),
                       "koi works on this project (false: it is skipped)", "general"))
    out.append(Setting("project.repo", "project", "path", None, "the project's git repository (required)",
                       "general"))
    out.append(Setting("tool", "project", "enum", _default(config_mod.Config, "tool"),
                       "agent tool that runs the roles; a workflow stage can override it", "general",
                       choices=tuple(executors.project_names())))
    out.append(Setting("fallback_tool", "project", "enum", "",
                       "agent tool used instead of `tool` while the primary's usage gate is closed; empty = off. Eligible stages (see fallback_stages and fallback_max_complexity; never `risk: sensitive`, never command stages) run on it instead of pausing; the event log says `stage X on <tool> (fallback: <primary tool> paused)`, the run row has `fallback = 1`, and such runs never feed Claude's model learning. A failed fallback run is not repeated on the fallback tool: it retries on the primary tool once the gate opens",
                       "general", choices=("", *executors.project_names())))
    out.append(Setting("fallback_stages", "project", "list_str", [],
                       "workflow stage ids allowed to fall back (empty = none; command stages never do)", "general"))
    out.append(Setting("fallback_max_complexity", "project", "enum", "small",
                       "largest ticket complexity that may fall back (sensitive tickets never do)", "general",
                       choices=config_mod.TIERS))
    out.append(Setting("tool_limits", "project", "map", {},
                       "optional per-day run cap for every tool except claude, `<tool>: {runs_per_day: N}` (codex, copilot, gemini, local-ai; fallback runs count too); "
                       "such tools never wait for the Claude `/usage` gate; those billed by API (codex) also stop at "
                       "`billing.per_day_usd`/`per_month_usd` of their own reported cost; `command` stages are never gated; absent = no run cap", "general"))
    for section, (cls, specs) in _SECTIONS.items():
        for name, spec in specs.items():
            key = settings_aliases.canonical(f"{section}.{name}")
            add(key, "project", spec, _default(cls, name))
    out.append(Setting(deploy_config.KEY, "project", "map", {},
                       "how to deploy each environment, `<name>: {run, after: merge|release|manual, health, health_wait_s, "
                       "timeout_min}` (docs/deploy.md). koi runs the commands on this machine with your keys. Set it yourself with "
                       "`koi config edit`; agents and the dashboard cannot", "commands"))
    out.append(Setting(remote_data_config.KEY, "project", "map", {},
                       "how to fetch a copy of data from another machine, `<name>: {run, every_hours, timeout_min}` "
                       "(docs/data.md). koi runs the commands on this machine with your keys; each run gets its own copy. Set it "
                       "yourself with `koi config edit`; agents and the dashboard cannot", "data"))
    out += settings_models.build(Setting)
    for role in config_mod.ROLES:
        base = config_mod.DEFAULT_ROLES[role]
        for name, spec in _ROLE_FIELDS.items():
            add(f"roles.{role}.{name}", "project", spec, getattr(base, name), family=f"roles.<role>.{name}")
    for name in config_mod.SECRET_NAMES:
        group, help_ = _SECRETS.get(name, ("general", "secret"))
        scope = "secret_project" if name in config_mod.PROJECT_ONLY_SECRETS else "secret_shared"
        out.append(Setting(name, scope, "str", None, help_, group, secret=True))
    return {s.key: _live(s) for s in out}


REGISTRY: dict[str, Setting] = _build_registry()


def all_settings(group: str | None = None) -> list[Setting]:
    return [s for s in REGISTRY.values() if group is None or s.group == group]


def find(key: str) -> Setting:
    if key == "max_parallel":
        raise ValueError("unknown setting 'max_parallel': it was split. Use billing.max_parallel (agents at once "
                         "per project; machine-wide default with --scope global_default) or max_agents_total "
                         "(cap across all projects).")
    key = settings_aliases.canonical(key)
    if key in REGISTRY:
        return REGISTRY[key]
    close = difflib.get_close_matches(key, list(REGISTRY), n=3)
    hint = f" Did you mean: {', '.join(close)}?" if close else " See `koi config list`."
    raise ValueError(f"unknown setting {key!r}.{hint}")
