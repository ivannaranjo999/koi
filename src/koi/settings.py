"""The settings schema: one `Setting` per config key, the single source of truth for `koi config` and the
dashboard. Pure and importable (no CLI or web code).

Scopes and files (all under KOI_HOME, see paths.py):
    global          config/koi.yaml                 keys without a dot, e.g. `max_agents_total`
    project         config/projects/<n>.yaml        dotted keys, e.g. `billing.max_parallel`
    global_default  config/koi.yaml, under `defaults:`  any project key except PROJECT_ONLY: the machine-wide
                    default every project inherits (a project's own value wins)
    secret_shared   config/secrets.env              UPPER_CASE names from config.SECRET_NAMES
    secret_project  config/projects/<n>.env         the same names, for one project (overrides the shared file)

Defaults are read from the dataclasses in config.py, never repeated here. Secret values are never returned
and never appear in error messages.

A running koi re-reads a project's file when it changes (Engine.reload_config), so project settings apply
live (`restart=False`). Machine-wide settings, secrets, `project.repo` and `runner.kind` are fixed at start
(`restart=True`): a change applies the next time koi starts.

`python3 -m koi.settings --markdown` prints the settings table that README.md embeds.
"""

from __future__ import annotations

import difflib
import json
import math
import re
import sys
import tempfile
import textwrap
from dataclasses import MISSING, dataclass, fields, replace
from pathlib import Path
from typing import Any

import yaml

from koi import coauthor, config as config_mod, executors, mcp as mcp_mod, paths, skills as skills_mod, yamledit

SCOPES = ("global", "project", "global_default", "secret_shared", "secret_project")
SECRET_SCOPES = ("secret_shared", "secret_project")
TYPES = ("int", "float", "bool", "str", "enum", "list_int", "list_str", "path", "map")
GROUPS = {
    "billing": "subscription or API, agents at once, spending caps",
    "limits": "timeouts, attempts, how many agents and tickets at once",
    "git": "branches, push, pull requests, merging, releases",
    "models": "which Claude model each tier and role uses",
    "notifications": "Telegram",
    "runner": "Docker or local, image, CPU and memory",
    "brain": "the project brain (notes agents read first)",
    "mcp": "MCP servers agents may use (assigned per workflow stage)",
    "skills": "skills (SKILL.md folders) each role gets in its runs",
    "sweep": "test sweeps while koi is paused",
    "lane": "solo lane: small non-sensitive tickets built by one agent",
    "issues": "mirror tickets to issues on GitHub, Gitea/Forgejo or GitLab",
    "jobs": "idle jobs: free housekeeping when no agent is running",
    "general": "dashboard, where projects live, project on/off",
}

# dataclass fields that deliberately have no Setting (the coverage test reads this)
NOT_SETTINGS = {
    ("RoleConfig", "tools"): "tool allow-lists: edit with `koi config edit`",
    ("ModelsConfig", "routing"): "generated keys models.routing.<role>.<complexity>",
    ("ModelsConfig", "learning"): "generated keys models.learning.<name> (see _LEARNING)",
    ("GitConfig", "conflict_rules"): "list of {glob, command} mappings: edit with `koi config edit`",
}


@dataclass(frozen=True)
class Setting:
    key: str
    scope: str
    type: str
    default: Any = None
    help: str = ""
    group: str = "general"
    choices: tuple = ()
    min: float | None = None
    max: float | None = None
    secret: bool = False
    restart: bool = True  # False: a running koi picks the change up live (project settings)
    nullable: bool = False
    family: str = ""  # generated keys share one row in the docs, e.g. roles.<role>.model

    @property
    def label(self) -> str:
        """Human name for the UI; the key stays the identifier."""
        return label_for(self.key)

    @property
    def applies_to(self) -> str:
        """subscription, api or both: which billing mode makes this setting matter."""
        return APPLIES_TO.get(self.key, "both")

    @property
    def path(self) -> list[str]:
        """Where the key lives inside its YAML file."""
        return self.key.split(".")


# billing-mode relevance (default "both"); LABELS override the generated label (key -> text)
APPLIES_TO = {
    "billing.reserve_for_me": "subscription", "billing.pace": "subscription",
    "billing.pace_margin_week": "subscription", "billing.slow_band": "subscription",
    "CLAUDE_CODE_OAUTH_TOKEN": "subscription",
    "billing.per_ticket_usd": "api", "billing.per_day_usd": "api", "billing.per_month_usd": "api",
    "billing.warn_at": "api", "ANTHROPIC_API_KEY": "api",
}
LABELS = {
    "max_agents_total": "Agents at once (all projects)", "projects_root": "Projects folder", "dashboard": "Start dashboard",
    "dashboard_port": "Dashboard port", "dashboard_image": "Dashboard image",
    "dashboard_lan": "Dashboard on the LAN", "dashboard_lan_bind": "LAN address", "dashboard_lan_hostname": "LAN host name",
    "dashboard_device_days": "Paired device days", "tick_seconds": "Seconds between ticks",
    "project.enabled": "Project enabled", "project.repo": "Repository", "tool": "Agent tool", "fallback_tool": "Fallback tool",
    "billing.mode": "Billing mode", "billing.max_parallel": "Agents at once",
    "billing.reserve_for_me": "Usage kept for me", "billing.pace": "Pace", "billing.pace_margin_week": "Weekly pace margin", "billing.slow_band": "Slow-down band",
    "billing.per_ticket_usd": "Spending cap per ticket (USD)", "billing.per_day_usd": "Spending cap per day (USD)",
    "billing.per_month_usd": "Spending cap per month (USD)", "billing.warn_at": "Warn at share of cap",
    "runner.kind": "Runner", "runner.image": "Agent image", "runner.cpus": "CPU limit", "runner.memory": "Memory limit",
    "limits.run_timeout_min": "Run timeout (minutes)", "limits.max_attempts": "Attempts per stage",
    "limits.max_bounces": "Review rejections allowed", "limits.plan_ahead": "Tickets planned ahead",
    "git.auto_merge": "Merge automatically", "git.push": "Push branches", "git.open_pr": "Open pull requests",
    "git.release": "Release mode", "git.work_branch": "Work branch", "git.release_branch": "Release branch",
    "git.base_branch": "Base branch", "git.verify_command": "Verify command", "git.check_command": "Check command",
    "ANTHROPIC_API_KEY": "Anthropic API key", "CLAUDE_CODE_OAUTH_TOKEN": "Claude subscription token",
    "GITHUB_TOKEN": "GitHub token", "TELEGRAM_BOT_TOKEN": "Telegram bot token",
    "telegram.chat_ids": "Telegram chats", "brain.enabled": "Project brain enabled",
}


def label_for(key: str) -> str:
    if key in LABELS:
        return LABELS[key]
    parts = key.split(".")
    if parts[0] == "roles" and len(parts) == 3:
        return f"{parts[1].capitalize()}: {parts[2].replace('_', ' ')}"
    if key.startswith("models.routing.") and len(parts) == 4:
        return f"{parts[2].capitalize()}, {parts[3]} tickets: model tier"
    text = " ".join(parts[1:] if len(parts) > 1 else parts).replace("_", " ")
    return text[:1].upper() + text[1:]


class _Reset:
    def __repr__(self) -> str:
        return "RESET"


RESET = _Reset()  # apply_changes({key: RESET}) resets a key to its default


def _default(cls, name: str) -> Any:
    f = next(f for f in fields(cls) if f.name == name)
    if f.default is not MISSING:
        return f.default
    if f.default_factory is not MISSING:
        return f.default_factory()
    return None


# key -> (type, group, help, extra) for every plain dataclass field; defaults come from the dataclass
_GLOBAL = {
    "max_agents_total": ("int", "limits", "optional cap on agents at once across ALL projects; unset = no cap",
                         {"min": 1, "nullable": True}),
    "projects_root": ("path", "general", "where `koi project new` creates repositories", {}),
    "dashboard": ("bool", "general", "start the dashboard container with `koi up`", {}),
    "dashboard_port": ("int", "general", "port of the web dashboard", {"min": 1, "max": 65535}),
    "dashboard_image": ("str", "general", "Docker image of the dashboard", {}),
    "dashboard_lan": ("bool", "general", "also serve the dashboard on this machine's private LAN addresses (pairing needed)", {}),
    "dashboard_lan_bind": ("str", "general", "private IP to serve on; empty = detect automatically (never 0.0.0.0 or public)", {}),
    "dashboard_lan_hostname": ("str", "general", "optional extra name for the LAN dashboard, e.g. mypc.local", {}),
    "dashboard_device_days": ("int", "general", "days a paired device stays signed in", {"min": 1, "max": 365}),
    "tick_seconds": ("int", "limits", "seconds between supervisor ticks", {"min": 1}),
}

_LEARNING: dict[str, tuple] = {
    "enabled": ("bool", "models", "learn from past runs which model is good enough per kind of work", {}),
    "max_worse": ("float", "models", "a cheaper model may score this far below the best one (success rate)",
                  {"min": 0, "max": 1}),
    "min_samples": ("int", "models", "judged runs a model needs before the history counts", {"min": 1}),
    "explore_rate": ("float", "models", "chance to try one tier below the default (never on sensitive tickets)",
                     {"min": 0, "max": 1}),
    "half_life_days": ("float", "models", "older runs count half as much every this many days", {"min": 0.1}),
}

_SECTIONS: dict[str, tuple[type, dict[str, tuple]]] = {
    "billing": (config_mod.BillingConfig, {
        "mode": ("enum", "billing", "subscription (your Claude plan) or api (ANTHROPIC_API_KEY)",
                 {"choices": ("subscription", "api")}),
        "max_parallel": ("int", "billing", "agents at once for this project", {"min": 1}),
        "reserve_for_me": ("float", "billing", "subscription: share of each usage window kept for you",
                           {"min": 0, "max": 1}),
        "pace": ("enum", "billing", "subscription: even spreads the 5-hour session and the week, session or week paces only that one, burst uses it as fast as possible",
                 {"choices": ("even", "session", "week", "burst")}),
        "pace_margin_week": ("float", "billing", "subscription: the week may run this far ahead of its elapsed share before koi slows down",
                             {"min": 0, "max": 1}),
        "slow_band": ("float", "billing", "subscription: drop to 1 agent this far below the stop line",
                      {"min": 0, "max": 1}),
        "per_ticket_usd": ("float", "billing", "api mode: spending cap per ticket (USD)", {"min": 0}),
        "per_day_usd": ("float", "billing", "api mode: spending cap per day (USD)", {"min": 0}),
        "per_month_usd": ("float", "billing", "api mode: spending cap per month (USD)", {"min": 0}),
        "warn_at": ("float", "billing", "api mode: warn at this share of a cap", {"min": 0, "max": 1}),
    }),
    "runner": (config_mod.RunnerConfig, {
        "kind": ("enum", "runner", "docker (isolated, recommended) or local (runs on this machine)",
                 {"choices": ("docker", "local")}),
        "image": ("str", "runner", "agent image (build with `koi image build`)", {}),
        "cpus": ("str", "runner", "CPU limit of an agent container (docker --cpus)", {}),
        "memory": ("str", "runner", "memory limit of an agent container (docker --memory)", {}),
    }),
    "limits": (config_mod.LimitsConfig, {
        "run_timeout_min": ("int", "limits", "minutes before a run is stopped", {"min": 1}),
        "max_attempts": ("int", "limits", "failed runs per stage before a human is asked", {"min": 1}),
        "max_bounces": ("int", "limits", "review/test rejections before re-planning", {"min": 0}),
        "max_conflict_retries": ("int", "limits", "merge conflicts sent back for a rebase before a human is asked",
                                 {"min": 0}),
        "max_background": ("int", "limits", "non-AI commands (tests, rule commands) running at once in the background",
                           {"min": 1}),
        "conflict_resolver": ("bool", "limits", "on a merge conflict try automatic rules, then a small resolver agent, "
                              "before the programmer", {}),
        "max_replans": ("int", "limits", "times the planner re-plans a stuck ticket before a human is asked",
                        {"min": 0}),
        "plan_ahead": ("int", "limits", "planned-but-not-started tickets per project", {"min": 1}),
        "max_same_file": ("int", "limits", "most in-flight tickets that may touch the same file", {"min": 1}),
        "tick_seconds": ("int", "limits", "seconds between engine ticks", {"min": 1}),
        "remote_sync_minutes": ("int", "limits", "minutes between fetches of the remote", {"min": 0}),
    }),
    "git": (config_mod.GitConfig, {
        "remote": ("str", "git", "git remote koi pushes to", {}),
        "base_branch": ("str", "git", "legacy single-branch key: the default for release_branch", {}),
        "work_branch": ("str", "git", "agents branch from here and auto-merge lands here (null: release_branch)",
                        {"nullable": True}),
        "release_branch": ("str", "git", "where releases live (null: base_branch)", {"nullable": True}),
        "release": ("enum", "git", "auto: koi decides after each merge whether to release; manual: only `koi release`",
                    {"choices": ("auto", "manual")}),
        "release_every": ("int", "git", "merged tickets that justify a release on their own (0 = off)", {"min": 0}),
        "release_idle_blocked_hours": ("float", "git", "release when no tickets are open and only needs_human ones "
                                      "older than this many hours remain (0 = off)", {"min": 0}),
        "release_max_wait_days": ("float", "git", "release finished work anyway after it waited this many days without a "
                                  "clear release signal (docs-only or unclear; 0 = never force)", {"min": 0}),
        "release_debounce_minutes": ("float", "git", "after a merge wait this many minutes before a finished-feature "
                                     "or release_every release, so a burst of merges ships once (0 = no wait)",
                                     {"min": 0}),
        "release_ask_model": ("bool", "git", "unclear cases: ask the small model whether to release", {}),
        "push": ("bool", "git", "push branches that pass review and tests", {}),
        "open_pr": ("bool", "git", "open a PR when GITHUB_TOKEN is set (only when auto_merge is off)", {}),
        "auto_merge": ("bool", "git", "merge by itself once review and tests pass", {}),
        "verify_command": ("str", "git", "run on the merged code before pushing (null: skip)", {"nullable": True}),
        "co_author": ("str", "git", "Co-authored-by credit on commits: \"Name <email>\" (e.g. a GitHub noreply address) "
                      "instead of the requester's git identity, or off for none (null: the requester)",
                      {"nullable": True}),
        "commit_identity": ("enum", "git", "who authors commits: human-author (the requester or git.co_author authors, "
                            "koi is co-author), koi-author (koi authors, requester co-authors), off (no credit)",
                            {"choices": ("human-author", "koi-author", "off")}),
        "verify_timeout_min": ("int", "git", "minutes the verify command may run", {"min": 1}),
        "check_command": ("str", "git", "full check koi runs once on the ticket branch after the tester passes, "
                          "without AI (empty: verify_command; off: none; a different command means merge verifies again)", {}),
        "check_timeout_min": ("int", "git", "minutes the check may run (0: verify_timeout_min)", {"min": 0}),
        "delete_merged_branch": ("bool", "git", "delete a ticket branch after it is merged", {}),
        "self_update": ("bool", "git", "this project is koi itself: pull and restart after merging", {}),
        "integrate_early": ("bool", "git", "after each merge, merge the work branch into in-flight branches", {}),
    }),
    "models": (config_mod.ModelsConfig, {
        "small": ("str", "models", "model of the small tier", {}),
        "medium": ("str", "models", "model of the medium tier", {}),
        "large": ("str", "models", "model of the large tier", {}),
        "default_complexity": ("enum", "models", "complexity of tickets the planner has not rated",
                               {"choices": config_mod.TIERS}),
        "escalate": ("bool", "models", "failed attempts or rejections move the next run up a tier", {}),
        "escalate_after": ("int", "models", "failures per tier step (1: one tier up per failure)", {"min": 1}),
    }),
    "brain": (config_mod.BrainConfig, {
        "enabled": ("bool", "brain", "give agents the project brain and update it after merges", {}),
        "path": ("path", "brain", "where the notes live (null: projects/<n>/brain)", {"nullable": True}),
        "max_note_lines": ("int", "brain", "longer notes are rejected", {"min": 1}),
        "max_context_bytes": ("int", "brain", "area notes stop being added to a run's context past this size",
                              {"min": 0}),
        "append_only": ("list_str", "brain", "notes agents only add lines to", {}),
        "skeleton": ("bool", "brain", "give agents code outlines per ticket area and refresh them while paused", {}),
    }),
    "mcp": (config_mod.McpConfig, {
        "servers": ("map", "mcp", "MCP servers by name (stdio: command + args; http/sse: url; env, secret_env = variable "
                    "NAMES, headers, secret_headers = header -> variable NAME, description, enabled, "
                    "writes_outside_repo, approved_stages). A workflow stage uses them with `mcp:`; secret values "
                    "stay in the .env files. A project's entry for a server name overrides the machine-wide one. "
                    "Edit with `koi config edit`", {}),
    }),
    "skills": (config_mod.SkillsConfig, {
        "roles": ("map", "skills", "skills per role: `<role>: [skill names]`; names are bundled skills or folders in "
                  "config/skills/. Copied into each run's ctx/skills/ and listed in its prompt. A workflow stage's "
                  "`skills:` overrides this (`[]` = none); a project's list for a role replaces the machine-wide one", {}),
    }),
    "lane": (config_mod.LaneConfig, {
        "solo": ("bool", "lane", "a ticket rated `complexity: small` and `risk: normal` is built by one programmer run "
                 "(plan, build, test) and the reviewer is skipped per solo_review; test and merge gates stay. Medium, "
                 "large and sensitive tickets keep the full pipeline", {}),
        "solo_review": ("enum", "lane", "when a solo-lane ticket is still reviewed: always, never, or "
                        "sensitive_or_medium (only tickets that are not solo, i.e. sensitive or medium+)",
                        {"choices": config_mod.SOLO_REVIEW}),
    }),
    "sweep": (config_mod.SweepConfig, {
        "enabled": ("bool", "sweep", "while paused, run the tests on the work and release branch tips and file "
                    "bug / flaky tickets (no AI tokens)", {}),
        "reruns": ("int", "sweep", "reruns of failing tests (all fail: failing, any pass: flaky)", {"min": 0}),
        "interval_h": ("float", "sweep", "least hours before the same commit of a branch is swept again (a new commit is swept right away)", {"min": 0}),
    }),
    "issues": (config_mod.IssuesConfig, {
        "mode": ("enum", "issues", "off: nothing is sent; mirror: keep one issue per ticket current (needs a token)",
                 {"choices": ("off", "mirror")}),
        "provider": ("str", "issues", "github, gitea (also Forgejo) or gitlab; empty: detect from the git remote", {}),
        "base_url": ("str", "issues", "tracker URL of a self-hosted host (empty: detect from the git remote)", {}),
        "label_prefix": ("str", "issues", "prefix of the labels koi puts on issues", {}),
        "events": ("list_str", "issues", "ticket events that update the issue: created, status, started, merged, "
                   "released, needs_human", {}),
    }),
    "jobs": (config_mod.JobsConfig, {
        "enabled": ("bool", "jobs", "run idle jobs (no AI tokens) when nothing better is going on; set it machine-wide under defaults:", {}),
        "disabled": ("list_str", "jobs", "names of idle jobs that never run", {}),
    }),
    "telegram": (config_mod.TelegramConfig, {
        "chat_ids": ("list_int", "notifications", "Telegram chats koi answers and notifies", {}),
    }),
}

_ROLE_FIELDS = {
    "model": ("str", "models", "auto (pick by ticket complexity) or a fixed model for this role, e.g. opus", {}),
    "max_parallel": ("int", "limits", "agents of this role at once", {"min": 0}),
    "max_turns": ("int", "limits", "most agent turns per run of this role", {"min": 1}),
}

_SECRETS = {
    "ANTHROPIC_API_KEY": ("billing", "API key for billing.mode api"),
    "CLAUDE_CODE_OAUTH_TOKEN": ("billing", "subscription token from `claude setup-token`"),
    "GITHUB_TOKEN": ("git", "opens pull requests and mirrors issues (fine-grained, this repo only: pull requests and issues write)"),
    "GITEA_TOKEN": ("issues", "issue mirror on Gitea/Forgejo (scope: write:issue on this repo only)"),
    "GITLAB_TOKEN": ("issues", "issue mirror on GitLab (scope: api, project access token of this repo)"),
    "TELEGRAM_BOT_TOKEN": ("notifications", "token of your Telegram bot"),
}


RESTART_KEYS = {"project.repo", "runner.kind"}  # project settings koi fixes at start
PROJECT_ONLY = {"project.repo", "project.enabled", "runner.kind"}  # never written machine-wide


def _live(s: Setting) -> Setting:
    if s.scope == "project" and s.key not in RESTART_KEYS:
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
    out.append(Setting("project.enabled", "project", "bool", _default(config_mod.Config, "enabled"),
                       "koi works on this project (false: it is skipped)", "general"))
    out.append(Setting("project.repo", "project", "path", None, "the project's git repository (required)",
                       "general"))
    out.append(Setting("tool", "project", "enum", _default(config_mod.Config, "tool"),
                       "agent tool that runs the roles; a workflow stage can override it", "general",
                       choices=tuple(executors.project_names())))
    out.append(Setting("fallback_tool", "project", "enum", "",
                       "agent tool used instead of `tool` while the primary's usage gate is closed; empty = off. Eligible stages (see fallback_stages and fallback_max_complexity; never `risk: sensitive`, never command stages) run on it instead of pausing; the event log says `stage X on <tool> (fallback: Claude paused)`, the run row has `fallback = 1`, and such runs never feed Claude's model learning. A failed fallback run retries on the primary tool once the gate opens",
                       "general", choices=("", *executors.project_names())))
    out.append(Setting("fallback_stages", "project", "list_str", [],
                       "workflow stage ids allowed to fall back (empty = none; command stages never do)", "general"))
    out.append(Setting("fallback_max_complexity", "project", "enum", "small",
                       "largest ticket complexity that may fall back (sensitive tickets never do)", "general",
                       choices=config_mod.TIERS))
    out.append(Setting("tool_limits", "project", "map", {},
                       "optional per-day run cap for a non-Claude tool, `<tool>: {runs_per_day: N}` (e.g. codex: 20 runs); "
                       "such tools skip the Claude `/usage` gate and also stop at `billing.per_day_usd`/`per_month_usd` of "
                       "their own reported cost; `command` stages are never gated; absent = no run cap", "general"))
    for section, (cls, specs) in _SECTIONS.items():
        for name, spec in specs.items():
            add(f"{section}.{name}", "project", spec, _default(cls, name))
    for name, spec in _LEARNING.items():
        add(f"models.learning.{name}", "project", spec, _default(config_mod.LearningConfig, name))
    routing = config_mod._default_routing()
    for role in config_mod.ROLES:
        for complexity in config_mod.TIERS:
            out.append(Setting(f"models.routing.{role}.{complexity}", "project", "enum", routing[role][complexity],
                               "model tier this role uses for tickets of this complexity", "models",
                               choices=config_mod.TIERS, family="models.routing.<role>.<complexity>"))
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
    if key in REGISTRY:
        return REGISTRY[key]
    close = difflib.get_close_matches(key, list(REGISTRY), n=3)
    hint = f" Did you mean: {', '.join(close)}?" if close else " See `koi config list`."
    raise ValueError(f"unknown setting {key!r}.{hint}")


# ------------------------------------------------------------------ parse and validate
_TRUE = {"true", "yes", "on", "1"}
_FALSE = {"false", "no", "off", "0"}


def _what(s: Setting, text: Any) -> str:
    """The offending input, for messages; secrets are never shown."""
    return "" if s.secret else f" (got {text!r})"


def _split_list(text: str) -> list:
    t = text.strip()
    if t.startswith("["):
        try:
            v = yaml.safe_load(t)
        except yaml.YAMLError:
            raise ValueError("not a valid list")
        if not isinstance(v, list):
            raise ValueError("not a valid list")
        return v
    return [x for x in re.split(r"[,\s]+", t) if x]


def parse(setting: Setting, text: Any) -> Any:
    """A CLI string or a JSON value -> the typed value. Raises ValueError with a human message."""
    s = setting
    if not isinstance(text, str):
        if text is None and (s.nullable or s.secret):
            return None
        if s.type == "float" and isinstance(text, int) and not isinstance(text, bool):
            return float(text)
        return text  # validate() checks the type
    raw = text
    text = text.strip()
    if s.secret:
        return raw.rstrip("\r\n")
    if s.nullable and text.lower() in ("", "null", "none", "~"):
        return None
    try:
        if s.type == "int":
            return int(text)
        if s.type == "float":
            v = float(text)
            if not math.isfinite(v):
                raise ValueError
            return v
        if s.type == "bool":
            low = text.lower()
            if low in _TRUE:
                return True
            if low in _FALSE:
                return False
            raise ValueError
        if s.type == "list_int":
            return [int(x) for x in _split_list(text)]
        if s.type == "list_str":
            return [str(x) for x in _split_list(text)]
        if s.type == "map":
            v = yaml.safe_load(text)
            if not isinstance(v, dict):
                raise ValueError
            return v
    except (ValueError, yaml.YAMLError):
        raise ValueError(f"{s.key}: expected {_expect(s)}{_what(s, raw)}") from None
    return text


def _expect(s: Setting) -> str:
    return {
        "int": "a whole number", "float": "a number", "bool": "true or false (yes/no, on/off)",
        "list_int": "a list of whole numbers, e.g. 1,2 or [1, 2]", "list_str": "a list, e.g. a,b or [a, b]",
        "enum": "one of " + ", ".join(map(str, s.choices)), "path": "a path", "str": "text",
        "map": "a mapping (name: {...}); use `koi config edit` for long ones",
    }[s.type]


def validate(setting: Setting, value: Any) -> Any:
    """Check a typed value; returns it (ints become floats for float settings). Raises ValueError."""
    s = setting
    bad = ValueError(f"{s.key}: expected {_expect(s)}{_what(s, value)}")
    if value is None:
        if s.nullable:
            return None
        raise ValueError(f"{s.key}: a value is required" + ("" if s.secret else "; use `koi config unset` "
                                                                                 "to go back to the default"))
    if s.secret:
        if not isinstance(value, str) or not value:
            raise ValueError(f"{s.key}: expected a non-empty secret")
        try:
            yamledit.env_quote(value)
        except ValueError as e:
            raise ValueError(f"{s.key}: {e}") from None
        return value
    if s.type in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise bad
        if s.type == "int" and not isinstance(value, int):
            raise bad
        if s.type == "float":
            value = float(value)
            if not math.isfinite(value):
                raise bad
        if s.min is not None and value < s.min:
            raise ValueError(f"{s.key}: must be at least {s.min}{_what(s, value)}")
        if s.max is not None and value > s.max:
            raise ValueError(f"{s.key}: must be at most {s.max}{_what(s, value)}")
        return value
    if s.type == "bool":
        if not isinstance(value, bool):
            raise bad
        return value
    if s.type == "enum":
        if value not in s.choices:
            raise bad
        return value
    if s.type in ("str", "path"):
        if not isinstance(value, str) or not value.strip() or "\n" in value:
            raise ValueError(f"{s.key}: expected non-empty text on one line{_what(s, value)}")
        if s.key == "git.co_author" and not coauthor.valid_setting(value):
            raise ValueError(f"{s.key}: expected Name <email> or off{_what(s, value)}")
        return value
    if s.type == "map":
        if not isinstance(value, dict):
            raise bad
        if s.key == "tool_limits":
            try:
                config_mod._build_tool_limits(value)
            except ValueError as e:
                raise ValueError(str(e)) from None
        if s.key == "skills.roles":
            errs = skills_mod.check_roles(value)
            if errs:
                raise ValueError(f"{s.key}: {'; '.join(errs)}")
        if s.key == "mcp.servers":
            try:
                mcp_mod.load_servers(value)
            except ValueError as e:
                raise ValueError(f"{s.key}: {e}") from None
        return value
    if s.type in ("list_int", "list_str"):
        item = int if s.type == "list_int" else str
        if not isinstance(value, list) or any(isinstance(v, bool) or not isinstance(v, item) for v in value):
            raise bad
        if item is str and any(not v.strip() or "\n" in v for v in value):
            raise bad
        return list(value)
    raise bad


# ------------------------------------------------------------------ files
def machine_wide_ok(setting: Setting) -> bool:
    """True when the key may also be written as a machine-wide default (`defaults:` in koi.yaml)."""
    return setting.scope == "project" and not setting.secret and setting.key not in PROJECT_ONLY


def _check_scope(setting: Setting, scope: str) -> None:
    if scope not in SCOPES:
        raise ValueError(f"unknown scope {scope!r} (one of {', '.join(SCOPES)})")
    if scope == "global_default":
        if not machine_wide_ok(setting):
            raise ValueError(f"{setting.key} cannot be set machine-wide (it is a {setting.scope} setting"
                             + (", per project only)" if setting.key in PROJECT_ONLY else ")"))
        return
    ok = scope in SECRET_SCOPES if setting.secret else scope == setting.scope
    if not ok:
        raise ValueError(f"{setting.key} is a {setting.scope} setting, not {scope}")


def _path_for(setting: Setting, scope: str) -> list[str]:
    """Where the key lives inside the YAML file of `scope`."""
    return ["defaults", *setting.path] if scope == "global_default" else setting.path


def file_for(scope: str, name: str | None = None) -> Path:
    """The file a scope lives in. Project scopes need the project name."""
    if scope in ("global", "global_default"):
        return paths.global_config()
    if scope == "secret_shared":
        return paths.secrets_env()
    if not name:
        raise ValueError(f"{scope} settings need a project (pass -p NAME)")
    if scope == "project":
        return paths.project_config(name)
    if scope == "secret_project":
        return paths.project_env(name)
    raise ValueError(f"unknown scope {scope!r}")


def _read(scope: str, name: str | None) -> str:
    path = file_for(scope, name)
    if path.exists():
        return path.read_text()
    if scope == "project":
        raise ValueError(f"no project named {name!r} (run `koi init`)")
    return ""


def _lookup(data: Any, path: list[str]) -> tuple[bool, Any]:
    for p in path:
        if not isinstance(data, dict) or p not in data:
            return False, None
        data = data[p]
    return True, data


def get(scope: str, name: str | None, key: str) -> dict:
    """{key, value, default, is_default, set, restart}. For secrets only {key, secret, set, is_default}: the
    value is never returned. `set` means the key is in the file; `value` falls back to the default."""
    s = find(key)
    _check_scope(s, scope)
    text = _read(scope, name)
    if s.secret:
        present = s.key in config_mod.parse_dotenv(text)
        return {"key": s.key, "secret": True, "set": present, "is_default": not present, "restart": s.restart}
    try:
        data = yaml.safe_load(text) if text else None
    except yaml.YAMLError as e:
        raise ValueError(f"{file_for(scope, name)} is not valid YAML: {e}") from None
    present, value = _lookup(data, _path_for(s, scope))
    if not present:
        value = s.default
    return {"key": s.key, "value": value, "default": s.default, "is_default": value == s.default,
            "set": present, "restart": s.restart or scope == "global_default"}


def check_text(scope: str, name: str | None, text: str) -> None:
    """Raise ValueError when `text` would not load as this scope's file (checked on a temp copy)."""
    if scope in SECRET_SCOPES:
        config_mod.parse_dotenv(text)
        return
    with tempfile.TemporaryDirectory(prefix="koi-config-") as d:
        tmp = Path(d) / ("koi.yaml" if scope in ("global", "global_default") else f"{name}.yaml")
        tmp.write_text(text)
        try:
            if scope in ("global", "global_default"):
                config_mod.load_global(tmp)
            else:
                config_mod.load(tmp, with_secrets=False)
        except Exception as e:  # any loader failure means koi would not start with this file
            detail = f"missing key {e}" if isinstance(e, KeyError) else str(e)
            raise ValueError(f"the change would break the config: {detail}") from None


def write_file(scope: str, name: str | None, text: str) -> Path:
    """Back up the current file and replace it atomically (.env files: mode 600)."""
    path = file_for(scope, name)
    yamledit.backup(path)
    yamledit.atomic_write(path, text, mode=0o600 if scope in SECRET_SCOPES else None)
    return path


def apply_changes(scope: str, name: str | None, changes: dict[str, Any]) -> Path | None:
    """Validate every change first, then write the file once. A value of RESET goes back to the default.
    Returns the file written, or None when nothing changed. Raises ValueError and writes nothing on error."""
    plan: list[tuple[Setting, Any]] = []
    errors: list[str] = []
    for key, raw in changes.items():
        try:
            s = find(key)
            _check_scope(s, scope)
            plan.append((s, RESET if raw is RESET else validate(s, parse(s, raw))))
        except ValueError as e:
            errors.append(str(e))
    if errors:
        raise ValueError("\n".join(errors))
    old = _read(scope, name)
    new = old
    for s, value in plan:
        if scope in SECRET_SCOPES:
            new = yamledit.env_unset(new, s.key) if value is RESET else yamledit.env_set(new, s.key, value)
        elif value is RESET:
            new = yamledit.delete_key(new, _path_for(s, scope))
            if scope == "global_default":
                new = _prune_empty(new, ["defaults", *s.path[:-1]])
        else:
            new = yamledit.set_value(new, _path_for(s, scope), value)
    if new != old and scope in ("global", "global_default"):
        new = _migrate_legacy(new)
    if new == old:
        if scope in SECRET_SCOPES and file_for(scope, name).exists():
            file_for(scope, name).chmod(0o600)
        return None
    check_text(scope, name, new)
    return write_file(scope, name, new)


def _prune_empty(text: str, path: list[str]) -> str:
    """Remove `path` and its parents while they are empty, so no `defaults:` (null) is left in the file."""
    while path:
        ok, value = _lookup(yaml.safe_load(text) if text.strip() else None, path)
        if not ok or value not in (None, {}):
            break
        text = yamledit.delete_key(text, path)
        path = path[:-1]
    return text


def _migrate_legacy(text: str) -> str:
    """A top-level `max_parallel` in koi.yaml becomes `defaults.billing.max_parallel` (only if that is unset)."""
    data = yaml.safe_load(text) if text.strip() else None
    if not isinstance(data, dict) or "max_parallel" not in data:
        return text
    old = data["max_parallel"]
    if isinstance(old, int) and not isinstance(old, bool) and old >= 1 and not _lookup(data, ["defaults", "billing", "max_parallel"])[0]:
        text = yamledit.set_value(text, ["defaults", "billing", "max_parallel"], old)
    return yamledit.delete_key(text, ["max_parallel"])


def set_value(scope: str, name: str | None, key: str, value: Any) -> Path | None:
    return apply_changes(scope, name, {key: value})


def reset_to_default(scope: str, name: str | None, key: str) -> Path | None:
    """Remove the key from its file (a .env key becomes an empty `KEY=` placeholder)."""
    return apply_changes(scope, name, {key: RESET})


def resolve(name: str | None, key: str) -> dict:
    """Where a key's effective value comes from for project `name`:
    {key, value, origin, project_value, machine_value, default, set_in_project, set_in_machine}.
    origin is "project", "machine-wide" or "built-in default" (secrets: "not set" instead of the default,
    and no values at all). A global setting (no project) only has the machine level."""
    s = find(key)
    if s.secret:
        project_set = bool(name) and s.key in config_mod.parse_dotenv(_read("secret_project", name))
        machine_set = s.scope == "secret_shared" and s.key in config_mod.parse_dotenv(_read("secret_shared", None))
        origin = "project" if project_set else "machine-wide" if machine_set else "not set"
        return {"key": s.key, "secret": True, "origin": origin, "set": project_set or machine_set,
                "set_in_project": project_set, "set_in_machine": machine_set}
    if s.scope == "global":
        g = get("global", None, key)
        return {"key": s.key, "value": g["value"], "origin": "machine-wide" if g["set"] else "built-in default",
                "project_value": None, "machine_value": g["value"] if g["set"] else None, "default": s.default,
                "set_in_project": False, "set_in_machine": g["set"]}
    mach = get("global_default", None, key) if machine_wide_ok(s) else None
    proj = get("project", name, key)
    in_machine = bool(mach and mach["set"])
    origin = "project" if proj["set"] else "machine-wide" if in_machine else "built-in default"
    value = proj["value"] if proj["set"] else mach["value"] if in_machine else s.default
    return {"key": s.key, "value": value, "origin": origin,
            "project_value": proj["value"] if proj["set"] else None,
            "machine_value": mach["value"] if in_machine else None, "default": s.default,
            "set_in_project": proj["set"], "set_in_machine": in_machine}


def overrides(key: str) -> list[str]:
    """Projects whose own file sets `key` (so a machine-wide change does not reach them)."""
    s = find(key)
    out = []
    for name in config_mod.projects():
        try:
            if s.secret:
                hit = s.key in config_mod.parse_dotenv(_read("secret_project", name))
            else:
                hit = get("project", name, key)["set"]
        except ValueError:
            continue  # an unreadable project file overrides nothing we can tell
        if hit:
            out.append(name)
    return out


def read_path(scope: str, name: str | None, path: list[str]) -> tuple[bool, Any]:
    """(present, value) of a YAML key that has no Setting of its own, e.g. `workflow`. Not for secrets."""
    text = _read(scope, name)
    try:
        data = yaml.safe_load(text) if text else None
    except yaml.YAMLError as e:
        raise ValueError(f"{file_for(scope, name)} is not valid YAML: {e}") from None
    return _lookup(data, path)


class _IndentedDumper(yaml.SafeDumper):
    """Lists indented under their key (`workflow:` then `  - id: x`), which koi's line-by-line YAML editor can re-read."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def block_text(scope: str, name: str | None, key: str, value: Any, text: str | None = None) -> str:
    """The file's text with the top-level `key` set to `value`. Nothing is written. A string stays one line;
    anything else (a list of stage mappings) is written as a YAML block, so comments inside the old block go."""
    old = _read(scope, name) if text is None else text
    new = yamledit.delete_key(old, [key])  # unchanged when the key is absent
    if isinstance(value, str) or value is None:
        new = yamledit.set_value(new, [key], value)
    else:
        if new and not new.endswith("\n"):
            new += "\n"
        new += yaml.dump({key: value}, Dumper=_IndentedDumper, default_flow_style=False, sort_keys=False, allow_unicode=True)
    if yaml.safe_load(new).get(key) != value:  # the editor's own check, repeated for block values
        raise ValueError(f"could not write {key} to {file_for(scope, name)}")
    return new


# ------------------------------------------------------------------ docs
def show(value: Any) -> str:
    """A value as YAML text (what `koi config get` prints)."""
    if value is None:
        return "null"
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    try:
        return yamledit.format_scalar(value)
    except ValueError:
        return str(value)


def _allowed(s: Setting) -> str:
    if s.secret:
        return "secret"
    if s.choices:
        return " \\| ".join(map(str, s.choices))
    parts = []
    if s.min is not None and s.max is not None:
        parts.append(f"{s.min}–{s.max}")
    elif s.min is not None:
        parts.append(f"≥ {s.min}")
    elif s.max is not None:
        parts.append(f"≤ {s.max}")
    if s.nullable:
        parts.append("or null")
    return " ".join(parts)


def _default_cell(s: Setting) -> str:
    if s.secret:
        return "—"
    if s.key == "project.repo":
        return "(required)"
    return f"`{show(s.default)}`"


def _where(s: Setting) -> str:
    if s.secret:
        return "project .env, shared .env" if s.scope == "secret_shared" else "project .env"
    if s.scope == "global":
        return "machine-wide"
    return "project and machine-wide" if machine_wide_ok(s) else "project"


def markdown() -> str:
    """The settings table for README.md (key | type | default | allowed | restart | help)."""
    lines = [
        "| key | type | default | allowed | restart | set in | help |",
        "|---|---|---|---|---|---|---|",
    ]
    families: dict[str, list[Setting]] = {}
    for s in REGISTRY.values():
        if s.family:
            families.setdefault(s.family, []).append(s)
    seen: set[str] = set()
    for s in REGISTRY.values():
        key, default, help_ = s.key, _default_cell(s), s.help
        if s.family:
            if s.family in seen:
                continue
            seen.add(s.family)
            members = families[s.family]
            key = s.family
            defaults = {show(m.default) for m in members}
            if len(defaults) == 1:
                default = f"`{defaults.pop()}`"
            elif s.family.startswith("roles."):
                default = ", ".join(f"{m.key.split('.')[1]} `{show(m.default)}`" for m in members)
            else:
                default = "per role (`koi config list`)"
        typ = "secret" if s.secret else s.type
        restart = "yes" if s.restart else "no"
        lines.append(f"| `{key}` | {typ} | {default} | {_allowed(s)} | {restart} | {_where(s)} | {help_} |")
    return "\n".join(lines) + "\n"


def epilog() -> str:
    """The settings per group, for `koi config -h`."""
    out = ["settings by group (koi config list --group G shows values):"]
    for group, about in GROUPS.items():
        keys = []
        for s in all_settings(group):
            k = s.family or s.key
            if k not in keys:
                keys.append(k)
        if keys:
            out.append(f"  {group}: {about}")
            out.append(textwrap.fill(", ".join(keys), 100, initial_indent="    ", subsequent_indent="    "))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["--markdown"]:
        print("usage: python3 -m koi.settings --markdown", file=sys.stderr)
        return 2
    sys.stdout.write(markdown())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
