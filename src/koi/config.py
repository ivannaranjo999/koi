"""Project configuration: config/projects/<n>.yaml under KOI_HOME, plus secrets.

Secrets precedence: the real environment, then config/projects/<n>.env, then config/secrets.env.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

from koi import deploy_config, effort as effort_mod, executors, local_ai, paths, remote_data_config, skills as skills_mod
from koi.arch_review import ArchitectureReviewConfig
from koi.config_build import build as _build
from koi.config_builders import (  # noqa: F401  (re-exported)
    _build_issues, _build_mcp, _build_planner, _build_proof, _build_skills, _build_tool_limits, _build_workflow,
    _legacy_billing, _yaml_off)
from koi.config_models import TIERS, LearningConfig, ModelsConfig, _build_models  # noqa: F401  (re-exported)
from koi.config_secrets import (  # noqa: F401  (re-exported; patch and read `_from_files` in config_secrets)
    PROJECT_ONLY_SECRETS, SECRET_NAMES, _from_files, _real_env, load_dotenv, load_secrets, parse_dotenv, read_dotenv)
from koi.config_sections import (  # noqa: F401  (re-exported)
    DEFAULT_SKILL_ROLES, ISSUE_EVENTS, PROOF_MODES, SOLO_REVIEW, AutoIdeasConfig, BillingConfig, BrainConfig, CodeConfig,
    GitConfig, IssuesConfig, JobsConfig, KnowledgeConfig, LaneConfig, LimitsConfig, McpConfig, PlannerConfig, ProofConfig,
    RunnerConfig, SkillsConfig, SweepConfig, TelegramConfig, default_skill_roles)
from koi.config_template import TEMPLATE  # noqa: F401  (re-exported)
from koi.questions import MODES as QUESTION_MODES  # noqa: F401  (re-exported)
from koi.role_defaults import DEFAULT_ROLES, ROLES, RoleConfig, _default_routing  # noqa: F401  (_default_routing: re-exported)
from koi.run_folders import RunsConfig
from koi.settings_aliases import fold_raw, git_section
from koi.workflow import Workflow, default_workflow


@dataclass
class Config:
    name: str
    repo: Path
    dir: Path  # human work dir: projects/<n>/ (board, brain, roles)
    billing: BillingConfig = field(default_factory=BillingConfig)
    runner: RunnerConfig = field(default_factory=RunnerConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    git: GitConfig = field(default_factory=GitConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    models: ModelsConfig = field(default_factory=ModelsConfig)
    brain: BrainConfig = field(default_factory=BrainConfig)
    knowledge: KnowledgeConfig = field(default_factory=KnowledgeConfig)
    code: CodeConfig = field(default_factory=CodeConfig)
    proof: ProofConfig = field(default_factory=ProofConfig)
    mcp: McpConfig = field(default_factory=McpConfig)
    skills: SkillsConfig = field(default_factory=SkillsConfig)
    sweep: SweepConfig = field(default_factory=SweepConfig)
    lane: LaneConfig = field(default_factory=LaneConfig)
    auto_ideas: AutoIdeasConfig = field(default_factory=AutoIdeasConfig)
    jobs: JobsConfig = field(default_factory=JobsConfig)
    runs: RunsConfig = field(default_factory=RunsConfig)
    architecture_review: ArchitectureReviewConfig = field(default_factory=ArchitectureReviewConfig)
    issues: IssuesConfig = field(default_factory=IssuesConfig)
    planner: PlannerConfig = field(default_factory=PlannerConfig)
    workflow: Workflow = field(default_factory=default_workflow)  # the pipeline the engine runs tickets through
    tool: str = executors.DEFAULT  # the executor (agent tool) that runs the roles; a stage's `tool` overrides it
    fallback_tool: str = ""  # executor used when the primary's usage gate is closed (empty = off); see koi.fallback
    fallback_stages: list[str] = field(default_factory=list)  # stage ids that may fall back (empty = none)
    fallback_max_complexity: str = "small"  # largest ticket complexity that may fall back
    tool_limits: dict[str, dict[str, int]] = field(default_factory=dict)  # per-tool caps, e.g. {codex: {runs_per_day: 20}}
    local: local_ai.LocalConfig = field(default_factory=local_ai.LocalConfig)  # the server of `tool: local-ai`
    deploy: dict[str, deploy_config.DeployEnv] = field(default_factory=dict)  # `commands.deploy`; empty = no deploys
    remote_data: dict[str, remote_data_config.RemoteData] = field(default_factory=dict)  # `data.remote`; empty = none
    enabled: bool = True
    roles: dict[str, RoleConfig] = field(default_factory=lambda: {k: RoleConfig(**vars(v)) for k, v in DEFAULT_ROLES.items()})
    state_dir: Path | None = None  # run data: state/projects/<n>/ (defaults to `dir`)
    secrets: dict[str, str] = field(default_factory=dict, repr=False)  # this project's resolved secrets

    def __post_init__(self) -> None:
        if self.state_dir is None:
            self.state_dir = self.dir

    @property
    def config_path(self) -> Path:
        return paths.project_config(self.name)

    @property
    def env_path(self) -> Path:
        return paths.project_env(self.name)

    @property
    def board_dir(self) -> Path:
        return self.dir / "board"

    @property
    def runs_dir(self) -> Path:
        return self.state_dir / "runs"

    @property
    def db_path(self) -> Path:
        return self.state_dir / paths.DB_NAME

    @property
    def pid_path(self) -> Path:
        return self.state_dir / paths.PID_NAME

    @property
    def release_lock_path(self) -> Path:
        return self.state_dir / paths.RELEASE_LOCK_NAME

    def secret(self, key: str) -> str | None:
        """A secret for this project (see load_secrets for the precedence)."""
        return self.secrets.get(key) or os.environ.get(key) or None

    @property
    def brain_dir(self) -> Path:
        """The project brain: `brain.path` (absolute, ~ expanded) or <project dir>/brain."""
        if self.brain.path:
            return Path(self.brain.path).expanduser().resolve()
        return self.dir / "brain"

    @property
    def brain_pending_dir(self) -> Path:
        """Notes from unmerged tickets, one folder per ticket, applied after the merge."""
        return self.dir / "brain-pending"

    @property
    def roles_dir(self) -> Path:
        """Optional per-project role prompt overrides (built by paths.project_roles_dir)."""
        return paths.project_roles_dir(self.name)


@dataclass
class KaiConfig:
    """`kai:` in config/koi.yaml: the assistant for using koi."""

    model: str = "opus"


@dataclass
class GlobalConfig:
    """config/koi.yaml: settings shared by every project on this machine."""

    max_parallel: int = 2  # legacy key: now only the machine-wide default for billing.max_parallel (per project)
    max_agents_total: int | None = None  # agents at once across all projects; None = no total cap
    defaults: dict = field(default_factory=dict)  # machine-wide defaults, same shape as a project yaml
    projects_root: str = "~/Code/koi-projects"  # where `koi project new` creates repositories
    new_project_tool: str = ""  # AI tool `koi init` and `koi project new|add` propose; "" = what this machine has
    dashboard: bool = True  # start the dashboard container with `koi up`
    dashboard_port: int = 7777
    dashboard_image: str = "koi-dash:latest"
    dashboard_lan: bool = False  # also serve the dashboard on this machine's private (LAN) addresses
    dashboard_lan_bind: str = ""  # "" = auto-detect private addresses; an explicit private IP overrides
    dashboard_lan_hostname: str = ""  # optional extra Host name, e.g. mypc.local
    dashboard_device_days: int = 30  # how long a paired device stays signed in (1..365)
    tick_seconds: int = 5
    backup_keep: int = 7  # daily archives of settings, boards and brains that stay; 0 = make none
    backup_secrets: bool = False  # also put the .env files into them
    home_max_gb: float = 0  # delete the oldest run folders of closed tickets when ~/.koi is bigger; 0 = no limit
    kai: KaiConfig = field(default_factory=KaiConfig)

    @property
    def projects_path(self) -> Path:
        return Path(self.projects_root).expanduser()


def load_global(path: Path | None = None) -> GlobalConfig:
    """config/koi.yaml (or `path`, e.g. a candidate copy being validated before it is written)."""
    path = path or paths.global_config()
    raw = yaml.safe_load(path.read_text()) if path.exists() else None
    g = _build(GlobalConfig, raw)
    kai = (raw or {}).get("kai")
    if kai is not None and not isinstance(kai, dict):
        raise ValueError("kai must be a mapping, e.g. `kai: {model: opus}`")
    g.kai = _build(KaiConfig, kai)
    if not isinstance(g.kai.model, str) or not g.kai.model or any(ch.isspace() for ch in g.kai.model):
        raise ValueError("kai.model must be a model name without spaces (e.g. opus or sonnet)")
    if g.new_project_tool not in ("", *executors.project_names()):
        raise ValueError(f"new_project_tool must be empty or one of {', '.join(executors.project_names())} "
                         f"(got {g.new_project_tool!r})")
    if not isinstance(g.defaults, dict):
        raise ValueError("defaults must be a mapping")
    if g.max_agents_total is not None and (not isinstance(g.max_agents_total, int) or g.max_agents_total < 1):
        raise ValueError("max_agents_total must be an integer >= 1")
    if isinstance(g.dashboard_device_days, bool) or not isinstance(g.dashboard_device_days, int) \
            or not 1 <= g.dashboard_device_days <= 365:
        raise ValueError("dashboard_device_days must be a whole number from 1 to 365")
    if type(g.backup_keep) is not int or g.backup_keep < 0:  # these three delete files or copy secrets: never guess
        raise ValueError("backup_keep must be a whole number of backups, 0 = make none")
    if not isinstance(g.backup_secrets, bool):
        raise ValueError("backup_secrets must be true or false")
    if type(g.home_max_gb) not in (int, float) or not 0 <= g.home_max_gb < float("inf"):
        raise ValueError("home_max_gb must be a number of GB, 0 = no limit")
    if not isinstance(g.dashboard_lan_bind, str) or not isinstance(g.dashboard_lan_hostname, str):
        raise ValueError("dashboard_lan_bind and dashboard_lan_hostname must be text")
    if g.dashboard_lan_bind.strip():
        from koi import lan  # local import: lan.py is stdlib only, keep config import-light
        if not lan.is_private(g.dashboard_lan_bind.strip()):
            raise ValueError("dashboard_lan_bind must be a private address (e.g. 192.168.x.x), never 0.0.0.0, :: or a public IP")
    g.defaults = _global_defaults(raw)
    return g


def _global_defaults(raw: Any) -> dict:
    """`defaults:` of config/koi.yaml; an old top-level `max_parallel` is the default `billing.max_parallel`."""
    raw = raw if isinstance(raw, dict) else {}
    d = raw.get("defaults")
    d = d if isinstance(d, dict) else {}
    mp = raw.get("max_parallel")
    return deep_merge({"billing": {"max_parallel": mp}}, d) if isinstance(mp, int) else copy.deepcopy(d)


def deep_merge(base: dict, over: dict) -> dict:
    """`over` on top of `base`: dicts merge recursively, anything else (scalars, lists) is replaced. Inputs are not changed."""
    out = dict(base)
    for k, v in over.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def layers(project: str | Path) -> tuple[dict, dict]:
    """(machine-wide defaults, the project's own raw yaml): later code can tell where a value comes from."""
    path = project if isinstance(project, Path) else paths.project_config(project)
    raw = yaml.safe_load(path.read_text()) or {}
    gpath = paths.global_config()
    graw = yaml.safe_load(gpath.read_text()) if gpath.exists() else None  # lenient: project loads don't need the rest
    return _global_defaults(graw), raw


def load(project: str | Path, *, with_secrets: bool = True) -> Config:
    """Load a project by name (config/projects/<name>.yaml) or from an explicit yaml file path.

    with_secrets=False skips reading the .env files (no os.environ changes): used to validate a candidate file.
    """
    defaults, own = layers(project)
    if isinstance(project, Path):
        name = (own.get("project") or {}).get("name", project.stem)
    else:
        name = project
    raw = deep_merge(fold_raw({k: v for k, v in defaults.items() if k != "project"}), fold_raw(own))
    proj = raw.get("project") or {}
    roles = {k: RoleConfig(**vars(v)) for k, v in DEFAULT_ROLES.items()}
    for role, overrides in (raw.get("roles") or {}).items():
        base = vars(roles.get(role, RoleConfig()))
        roles[role] = _build(RoleConfig, {**base, **(overrides or {})})
    tool = raw.get("tool") or executors.DEFAULT  # a missing key (old files) means claude
    if not isinstance(tool, str) or tool not in executors.project_names():
        raise ValueError(f"tool must be one of {', '.join(executors.project_names())} (got {tool!r})")
    fallback_tool = raw.get("fallback_tool") or ""
    if fallback_tool and (not isinstance(fallback_tool, str) or fallback_tool not in executors.project_names()):
        raise ValueError(f"fallback_tool must be empty or one of {', '.join(executors.project_names())} "
                         f"(got {fallback_tool!r})")
    fallback_stages = raw.get("fallback_stages") or []
    if not isinstance(fallback_stages, list) or not all(isinstance(x, str) for x in fallback_stages):
        raise ValueError("fallback_stages must be a list of stage ids")
    fallback_max = raw.get("fallback_max_complexity") or "small"
    if fallback_max not in TIERS:
        raise ValueError(f"fallback_max_complexity must be one of {', '.join(TIERS)} (got {fallback_max!r})")
    tool_limits = _build_tool_limits(raw.get("tool_limits"))
    mcp = _build_mcp(raw.get("mcp"))
    skills = _build_skills(raw.get("skills"))
    cfg = Config(
        name=name,
        repo=Path(proj["repo"]).expanduser(),
        dir=paths.project_dir(name),
        state_dir=paths.project_state_dir(name),
        billing=_build(BillingConfig, _legacy_billing(raw.get("billing"))),
        runner=_build(RunnerConfig, raw.get("runner")),
        limits=_build(LimitsConfig, raw.get("limits")),
        git=_build(GitConfig, git_section(raw)),
        telegram=_build(TelegramConfig, raw.get("telegram")),
        models=_build_models(raw.get("models")),
        brain=_build(BrainConfig, raw.get("brain")),
        knowledge=_build(KnowledgeConfig, raw.get("knowledge")),
        code=_build(CodeConfig, raw.get("code")),
        proof=_build_proof(raw.get("proof")),
        mcp=mcp,
        skills=skills,
        workflow=_build_workflow(raw.get("workflow"), mcp.parsed(), set(skills_mod.discover())),
        sweep=_build(SweepConfig, raw.get("sweep")),
        lane=_build(LaneConfig, raw.get("lane")),
        auto_ideas=_build(AutoIdeasConfig, raw.get("auto_ideas")),
        jobs=_build(JobsConfig, raw.get("jobs")),
        runs=_build(RunsConfig, raw.get("runs")),
        architecture_review=_build(ArchitectureReviewConfig, raw.get("architecture_review")),
        issues=_build_issues(raw.get("issues")),
        planner=_build_planner(raw.get("planner")),
        tool=tool,
        fallback_tool=fallback_tool,
        fallback_stages=list(fallback_stages),
        fallback_max_complexity=fallback_max,
        tool_limits=tool_limits,
        local=local_ai.build(raw.get("local")),
        deploy=deploy_config.for_project(name, own),  # never from the machine-wide defaults
        remote_data=remote_data_config.for_project(name, own),  # the same
        enabled=bool(proj.get("enabled", True)),
        roles=roles,
    )
    local_ai.validate(cfg)
    if cfg.billing.mode not in ("subscription", "api"):
        raise ValueError("billing.mode must be 'subscription' or 'api'")
    if cfg.billing.pace not in ("even", "session", "week", "burst"):
        raise ValueError("billing.pace must be 'even', 'session', 'week' or 'burst'")
    full, slow = cfg.billing.pace_week_full, cfg.billing.pace_week_slow
    for k, v in (("pace_week_full", full), ("pace_week_slow", slow)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
            raise ValueError(f"billing.{k} must be a number between 0 and 1")
    if full > slow:
        raise ValueError("billing.pace_week_full must not be larger than billing.pace_week_slow")
    margin = cfg.billing.pace_resume_margin
    if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not 0 <= margin <= 100:
        raise ValueError("billing.pace_resume_margin must be a number of points between 0 and 100")
    if cfg.runner.kind not in ("docker", "local"):
        raise ValueError("runner.kind must be 'docker' or 'local'")
    if not isinstance(cfg.runner.image, str) or not cfg.runner.image.strip() or any(c.isspace() for c in cfg.runner.image):
        raise ValueError("runner.image must be a docker image name or tag without spaces (e.g. koi-agent:latest)")
    if cfg.runner.tool_versions not in ("latest", "pinned"):
        raise ValueError("runner.tool_versions must be 'latest' or 'pinned'")
    size = cfg.runner.package_cache_gb
    if isinstance(size, bool) or not isinstance(size, (int, float)) or not 0 <= size < float("inf"):
        raise ValueError("runner.package_cache_gb must be a number of gigabytes, 0 = no cache")
    from koi import knowledge as knowledge_mod, mounts as mounts_mod
    knowledge_mod.validate(cfg.knowledge.sources)
    mounts_mod.validate(cfg.runner.mounts)
    cfg.runner.mounts_rw = mounts_mod.project_rw(own)
    if with_secrets:
        cfg.secrets = load_secrets(name)
    return cfg


def exists(name: str) -> bool:
    return paths.project_config(name).exists()


def projects() -> list[str]:
    """Names of the projects on this machine (config/projects/*.yaml)."""
    d = paths.projects_config_dir()
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.yaml"))


def find_project(name: str | None = None, cwd: Path | None = None) -> Config:
    """Pick a project by name, by KOI_PROJECT, by the repo containing cwd, or the only one there is."""
    name = name or os.environ.get("KOI_PROJECT")
    all_projects = projects()
    if name:
        if not exists(name):
            raise SystemExit(f"koi: no project named {name!r} (run `koi init`)")
        return load(name)
    cwd = (cwd or Path.cwd()).resolve()
    for pname in all_projects:
        cfg = load(pname)
        if cwd == cfg.repo.resolve() or cfg.repo.resolve() in cwd.parents:
            return cfg
    if len(all_projects) == 1:
        return load(all_projects[0])
    if not all_projects:
        raise SystemExit("koi: no projects yet. Run `koi init` inside a git repository.")
    raise SystemExit("koi: several projects exist; pass -p NAME or run inside the project's repo.")
