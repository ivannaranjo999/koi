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

from koi import deploy_config, effort as effort_mod, executors, local_ai, mcp as mcp_mod, paths, remote_data_config, skills as skills_mod
from koi.arch_review import ArchitectureReviewConfig
from koi.config_build import build as _build
from koi.config_models import TIERS, LearningConfig, ModelsConfig, _build_models  # noqa: F401  (re-exported)
from koi.questions import MODES as QUESTION_MODES
from koi.role_defaults import DEFAULT_ROLES, ROLES, RoleConfig, _default_routing  # noqa: F401  (_default_routing: re-exported)
from koi.run_folders import RunsConfig
from koi.settings_aliases import fold_raw, git_section
from koi.workflow import Workflow, parse_workflow, preset, validate

# Secrets are only ever read from the environment or koi's .env files (see load_secrets).
SECRET_NAMES = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "COPILOT_GITHUB_TOKEN", local_ai.KEY_ENV,
                "GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN")
# Per-project secrets kept only on Config, never put into the shared process environment.
PROJECT_ONLY_SECRETS = ("GITHUB_TOKEN",)


@dataclass
class BillingConfig:
    mode: str = "subscription"  # subscription | api
    max_parallel: int = 2
    reserve_for_me: float = 0.3  # subscription: share of each limit window left for interactive use
    pace: str = "even"  # subscription: even (session and week) | session | week | burst (use it as fast as possible)
    pace_week_full: float = 0.05  # subscription: full speed while the week is at most this far ahead of its elapsed share
    pace_week_slow: float = 0.10  # ...1 agent up to this far ahead (total), wait beyond
    slow_band: float = 0.2  # subscription: drop to 1 agent this far below the stop line
    per_ticket_usd: float = 5.0  # api mode caps
    per_day_usd: float = 30.0
    per_month_usd: float = 400.0
    warn_at: float = 0.8


@dataclass
class RunnerConfig:
    kind: str = "docker"  # docker | local
    image: str = "koi-agent:latest"
    cpus: str = "2"
    memory: str = "4g"
    mounts: list | None = None  # real data for agents (see koi.mounts); None = not decided yet, [] = none
    mount_copy_max_mb: int = 500  # a path bigger than this is not copied; it is mounted read-only
    mounts_rw: bool = False  # allow `rw` mounts (per project only)
    tool_versions: str = "latest"  # latest: the weekly tool_update job keeps the agent CLIs current | pinned: the Dockerfile's
    tool_check_paid: bool = False  # tool_update may send its test prompts also where a prompt costs money or uses your quota (api billing, codex, copilot)
    app_command: str = ""  # shell, run from the repo before the agent (docker only); "" = no app
    app_url: str = ""  # where the app answers inside the container, e.g. http://localhost:3000


@dataclass
class LimitsConfig:
    run_timeout_min: int = 45
    max_attempts: int = 2  # failed runs per stage before asking a human
    max_bounces: int = 3  # review/test rejections before re-planning
    max_conflict_retries: int = 3  # merge conflicts sent back to a rebase before a human is asked (not bounces)
    max_background: int = 2  # non-AI commands (tests, rule commands) that may run at once in the background pool
    max_checks: int = 1  # full checks at once (only for tickets with different files); the others wait (no AI)
    verify_cpus: str = ""  # CPUs of the merge verify container ("" = half the machine's cores, min 1)
    max_merging: int = 2  # more tickets than this waiting in Merging hold new programmer/uiux starts (finish before starting)
    conflict_resolver: bool = True  # at merge time: auto rules, then a small resolver agent, before the programmer
    max_resolver_runs: int = 3  # resolver runs per ticket (any outcome, never reset); then it merges without one (0 = unlimited)
    max_replans: int = 1  # times the planner re-plans a stuck ticket before a human is asked
    plan_ahead: int = 1  # planned-but-not-started tickets per project; other backlog tickets wait to be planned
    max_same_file: int = 3  # in-flight tickets that may touch the same file: 3 for projects from before T-389, new ones get 1
    learn_turns: bool = True  # size each run's turn cap from past turns of this role and complexity (role max_turns is the floor)
    max_turns_cap: int = 0  # highest learned turn cap (0 = 3x the role's max_turns)
    tick_seconds: int = 5
    remote_sync_minutes: int = 5


@dataclass
class GitConfig:
    remote: str = "origin"
    base_branch: str = "main"  # legacy single-branch key: the default for release_branch
    work_branch: str | None = None  # where agents branch from and auto-merge lands (default: release_branch)
    release_branch: str | None = None  # where releases live (default: base_branch)
    release: str = "auto"  # auto | manual: decide after each push to the work branch whether to release
    release_every: int = 5  # merged tickets that are enough for a release on their own; 0 = off
    release_idle_blocked_hours: float = 24  # no open tickets, only ones waiting for you this old: release; 0 = off
    release_max_wait_days: float = 3  # finished work waiting this long without a clear release signal (docs-only, unsure): release anyway; 0 = never
    release_debounce_minutes: float = 10  # wait this long after the last merge before a feature/release_every release; 0 = no debounce
    release_ask_model: bool = True  # unclear cases: ask the small model once (never release on its failure)
    push: bool = True  # push ready branches to the remote
    open_pr: bool = True  # open a PR when GITHUB_TOKEN is set (only when auto_merge is off)
    auto_merge: bool = False  # merge into the base branch by itself once review and tests pass
    verify_command: str | None = None  # run on the merged result before pushing, e.g. "python3 -m pytest -q"
    verify_timeout_min: int = 20
    verify_related_first: bool = True  # pytest verify: run the tests related to the change first, then the full suite
    check_command: str = ""  # full check koi runs once after the tester passes; "" = auto: `koi ci-check` when CI is found, else verify_command; "off" = none
    check_timeout_min: int = 0  # 0 = verify_timeout_min
    co_author: str | None = None  # "Name <email>" replaces the ticket requester in Co-authored-by trailers; "off" = none
    commit_identity: str = "human-author"  # human-author | koi-author | off: who authors commits (see coauthor.py)
    delete_merged_branch: bool = True
    self_update: bool = False  # this project is koi itself: pull and restart after merging
    integrate_early: bool = True  # after each merge, merge the work branch into the other in-flight branches
    # merge conflicts in generated files: [{glob: "docs/api/*.md", command: "make api-docs"}]; koi takes the
    # base version and rebuilds it with the command (see conflicts.py)
    conflict_rules: list[dict[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Old koi.yaml files only have base_branch: work == release, i.e. single-branch behaviour.
        self.release_branch = self.release_branch or self.base_branch
        self.work_branch = self.work_branch or self.release_branch
        if self.release not in ("auto", "manual"):
            raise ValueError("git.release must be 'auto' or 'manual'")
        if self.release_every < 0:
            raise ValueError("git.release_every must be 0 or more")
        if isinstance(self.release_idle_blocked_hours, bool) or not isinstance(
                self.release_idle_blocked_hours, (int, float)) or self.release_idle_blocked_hours < 0:
            raise ValueError("git.release_idle_blocked_hours must be 0 or more")
        if isinstance(self.release_max_wait_days, bool) or not isinstance(
                self.release_max_wait_days, (int, float)) or self.release_max_wait_days < 0:
            raise ValueError("git.release_max_wait_days must be 0 or more")
        if isinstance(self.release_debounce_minutes, bool) or not isinstance(
                self.release_debounce_minutes, (int, float)) or self.release_debounce_minutes < 0:
            raise ValueError("git.release_debounce_minutes must be 0 or more")
        if not isinstance(self.conflict_rules, list) or not all(
                isinstance(r, dict) and isinstance(r.get("glob"), str) and isinstance(r.get("command"), str)
                and set(r) <= {"glob", "command"} for r in self.conflict_rules):
            raise ValueError("git.conflict_rules must be a list of {glob, command}")


@dataclass
class BrainConfig:
    enabled: bool = True  # put the project brain into agent context and update it after merges
    path: str | None = None  # where the notes live (e.g. inside an Obsidian vault); default <project dir>/brain
    max_note_lines: int = 60  # longer notes are split into an index and sub-notes
    max_context_bytes: int = 24000  # area notes stop being added to a run's context past this size
    append_only: list[str] = field(default_factory=lambda: ["Decisions.md", "Log.md"])  # notes agents only add lines to
    skeleton: bool = True  # outline source per area while idle/paused and give agents the matching outlines


@dataclass
class KnowledgeConfig:
    sources: list = field(default_factory=list)  # notes from outside the repo, copied for each run (see koi.knowledge)


@dataclass
class CodeConfig:
    max_file_lines: int = 400  # files a ticket grows past this get a note for the reviewer (0 = off)
    max_test_file_lines: int = 800  # same for test files (0 = no limit)
    max_unrelated_lines: int = 40  # removing this many lines outside the plan's files goes back before review (0 = off)
    size_exclude: list[str] = field(default_factory=lambda: [
        "*.lock", "**/*.lock", "package-lock.json", "**/package-lock.json", "*.min.*", "**/*.min.*",
        "vendor/**", "**/vendor/**", "node_modules/**", "dist/**", "build/**", "**/migrations/**",
        "*.md", "**/*.md", "*.json", "**/*.json", "*.csv", "**/*.csv", "*.svg", "**/*.svg"])


PROOF_MODES = ("require", "warn", "off")


@dataclass
class ProofConfig:
    mode: str = "require"  # require | warn | off: proof (or a no_proof reason) before review
    run_command: str = ""  # how a user runs the product, e.g. `koi --help`, `npm start`
    url: str = ""  # page to screenshot once run_command serves it


@dataclass
class McpConfig:
    servers: dict = field(default_factory=dict)  # name -> server definition (see koi.mcp); none by default
    health_interval_min: int = 30  # background check every N min (0 = none)
    health_cache_s: int = 300  # a result younger than this is reused
    health_timeout_s: int = 30
    health_slow_ms: int = 3000
    health_on_down: str = "wait"  # wait | fail

    def parsed(self) -> dict:
        """The validated servers (name -> mcp.Server)."""
        return mcp_mod.load_servers(self.servers)


DEFAULT_SKILL_ROLES = {"uiux": ["ui-ux-pro-max"]}  # bundled default; a project clears it with `uiux: []`


def default_skill_roles(known) -> dict:
    """The bundled default roles whose skills all exist in `known` (names): what runs get without `skills.roles`."""
    return {r: list(n) for r, n in DEFAULT_SKILL_ROLES.items() if all(x in known for x in n)}


@dataclass
class SkillsConfig:
    roles: dict = field(default_factory=dict)  # role -> skill names copied into that role's runs (see koi.skills)


@dataclass
class PlannerConfig:
    questions: str = "auto"  # auto | never_wait | always_wait: may the planner's questions hold a ticket


@dataclass
class SweepConfig:
    enabled: bool = True  # while paused, run the tests on the work/release branch tips and file bug / flaky tickets
    reruns: int = 3  # reruns of failing tests (all fail = failing, any pass = flaky)
    interval_h: float = 12  # least hours between sweeps of one branch (an unchanged tip is not swept again within it)


@dataclass
class AutoIdeasConfig:
    enabled: bool = True  # koi files "koi-autogenerated: " tickets for what it finds (failing sweeps, ...); false = none
    max_open: int = 10  # stop filing new autogenerated tickets at this many open ones
    max_per_day: int = 5  # most autogenerated tickets filed per day
    outcome_streak: int = 3  # this many unverified/skipped/failed outcomes of one routine in a row raise a health alert
    koi_project: bool | None = None  # null = auto (true when this repo is koi's own source); true/false forces it


@dataclass
class LaneConfig:
    solo: bool = True  # a small, non-sensitive ticket is built by one agent (plan, build, test); the reviewer may be skipped
    solo_review: str = "sensitive_or_medium"  # always | never | sensitive_or_medium: when a solo-lane ticket is still reviewed

SOLO_REVIEW = ("always", "never", "sensitive_or_medium")


ISSUE_EVENTS = ("created", "status", "started", "merged", "released", "needs_human")


@dataclass
class IssuesConfig:
    mode: str = "off"  # off | mirror: keep one issue per ticket current on the git host's issue tracker
    provider: str = ""  # github | gitea | gitlab ("" = detect from the git remote)
    base_url: str = ""  # tracker URL for self-hosted hosts ("" = detect)
    label_prefix: str = "koi"  # labels are <prefix>:<status> etc.
    events: list[str] = field(default_factory=lambda: list(ISSUE_EVENTS))  # ticket events that update the issue


@dataclass
class TelegramConfig:
    chat_ids: list[int] = field(default_factory=list)


@dataclass
class JobsConfig:
    enabled: bool = True  # run idle jobs (no AI tokens) when nothing better is going on
    disabled: list[str] = field(default_factory=list)  # job names that never run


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
    workflow: Workflow = field(default_factory=lambda: preset("lean"))  # the pipeline the engine runs tickets through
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


def _build_mcp(raw: Any) -> McpConfig:
    m = _build(McpConfig, raw)
    if m.servers is None:
        m.servers = {}
    if m.health_on_down not in ("wait", "fail"):
        raise ValueError(f"mcp.health_on_down must be wait or fail, not {m.health_on_down!r}")
    m.parsed()  # raises ValueError naming the bad server
    return m


def _build_skills(raw: Any) -> SkillsConfig:
    s = _build(SkillsConfig, raw)
    if s.roles is None:
        s.roles = {}
    if isinstance(s.roles, dict):
        defaults = default_skill_roles(skills_mod.discover())
        s.roles = {**defaults, **s.roles}  # a role set by the user (even `[]`) replaces the default
    errors = skills_mod.check_roles(s.roles)
    if errors:
        raise ValueError("invalid skills: " + "; ".join(errors))
    return s


def _build_workflow(raw: Any, servers: dict | None = None, skills: Any = None) -> Workflow:
    wf = parse_workflow(raw)
    errors = validate(wf, servers, skills)
    if errors:
        raise ValueError("invalid workflow: " + "; ".join(errors))
    return wf


def _legacy_billing(data: Any) -> Any:
    """`billing.pace_margin_week` (before T-297) maps to pace_week_full=margin, pace_week_slow=margin+0.05."""
    if not isinstance(data, dict) or "pace_margin_week" not in data:
        return data
    data = dict(data)
    m = data.pop("pace_margin_week")
    if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 <= m <= 1:
        raise ValueError("billing.pace_margin_week must be a number between 0 and 1")
    data.setdefault("pace_week_full", m)
    data.setdefault("pace_week_slow", min(m + 0.05, 1))
    return data


def _yaml_off(value: Any) -> Any:
    """YAML 1.1 reads an unquoted `off` as False; enum modes take it as "off"."""
    return "off" if value is False else value


def _build_proof(raw: Any) -> ProofConfig:
    p = _build(ProofConfig, raw)
    p.mode = _yaml_off(p.mode)
    if p.mode not in PROOF_MODES:
        raise ValueError(f"proof.mode must be one of {', '.join(PROOF_MODES)}, not {p.mode!r}")
    return p


def _build_planner(raw: Any) -> PlannerConfig:
    p = _build(PlannerConfig, raw)
    if p.questions not in QUESTION_MODES:
        raise ValueError(f"planner.questions must be one of {', '.join(QUESTION_MODES)}, not {p.questions!r}")
    return p


def _build_issues(raw: Any) -> IssuesConfig:
    i = _build(IssuesConfig, raw)
    i.mode = _yaml_off(i.mode)
    if i.mode not in ("off", "mirror"):
        raise ValueError(f"issues.mode must be off or mirror, not {i.mode!r}")
    if i.provider not in ("", "github", "gitea", "gitlab", "forgejo"):
        raise ValueError(f"issues.provider must be github, gitea, gitlab or empty, not {i.provider!r}")
    bad = [e for e in i.events if e not in ISSUE_EVENTS]
    if bad:
        raise ValueError(f"unknown issues.events: {', '.join(map(str, bad))} (known: {', '.join(ISSUE_EVENTS)})")
    return i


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


# Values koi itself put into os.environ from .env files, so they are not mistaken for the real environment.
_from_files: dict[str, str] = {}


def read_dotenv(path: Path) -> dict[str, str]:
    """KEY=VALUE lines of a .env file; comments and empty `KEY=` placeholders are skipped."""
    if not path.exists():
        return {}
    return parse_dotenv(path.read_text())


def parse_dotenv(text: str) -> dict[str, str]:
    """The KEY=VALUE pairs of .env text, exactly as read_dotenv reads a file."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if value:  # an empty `KEY=` placeholder must not set an empty variable
            out[key] = value
    return out


def load_dotenv(path: Path, skip: tuple[str, ...] = ()) -> dict[str, str]:
    """Minimal .env loader into os.environ; never overrides variables already set. Returns the file's values."""
    values = read_dotenv(path)
    for key, value in values.items():
        if key not in skip and key not in os.environ:
            os.environ[key] = value
            _from_files[key] = value
    return values


def _real_env(key: str) -> str | None:
    value = os.environ.get(key)
    return value if value and _from_files.get(key) != value else None


def load_secrets(name: str) -> dict[str, str]:
    """Resolve secrets for one project: real environment, then config/projects/<n>.env, then config/secrets.env.

    Both files are also loaded into os.environ (setdefault; one supervisor serves several projects), except
    PROJECT_ONLY_SECRETS from the project file, which stay on the Config so they cannot leak to another project.
    """
    project = load_dotenv(paths.project_env(name), skip=PROJECT_ONLY_SECRETS)
    shared = load_dotenv(paths.secrets_env())
    out = {}
    for key in SECRET_NAMES:
        value = _real_env(key) or project.get(key) or shared.get(key)
        if value:
            out[key] = value
    return out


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
    if cfg.runner.kind not in ("docker", "local"):
        raise ValueError("runner.kind must be 'docker' or 'local'")
    if not isinstance(cfg.runner.image, str) or not cfg.runner.image.strip() or any(c.isspace() for c in cfg.runner.image):
        raise ValueError("runner.image must be a docker image name or tag without spaces (e.g. koi-agent:latest)")
    if cfg.runner.tool_versions not in ("latest", "pinned"):
        raise ValueError("runner.tool_versions must be 'latest' or 'pinned'")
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


def _build_tool_limits(raw) -> dict[str, dict[str, int]]:
    """`tool_limits: {codex: {runs_per_day: 20}}`; absent = no cap. Unknown tools or keys are errors."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("tool_limits must be a mapping of tool name to limits")
    out: dict[str, dict[str, int]] = {}
    for tool, lim in raw.items():
        if tool not in executors.names():
            raise ValueError(f"tool_limits: unknown tool {tool!r}; known: {', '.join(executors.names())}")
        if not isinstance(lim, dict) or set(lim) - {"runs_per_day"}:
            raise ValueError(f"tool_limits.{tool} must be a mapping with only `runs_per_day`")
        n = lim.get("runs_per_day")
        if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n < 1):
            raise ValueError(f"tool_limits.{tool}.runs_per_day must be a whole number of at least 1 (got {n!r})")
        out[tool] = {"runs_per_day": n} if n is not None else {}
    return out


TEMPLATE = """\
# koi project configuration. Secrets never go here: shared ones in ../secrets.env,
# this project's own ones (they override the shared file) in {name}.env next to this file.
project:
  name: {name}
  repo: {repo}

tool: claude                 # the agent tool that runs the roles (claude = Claude Code); a stage's tool: overrides it
# local:                     # tool, fallback_tool or a stage's tool: local-ai = your own OpenAI-compatible server
#   base_url: http://localhost:11434/v1   # as seen from this machine (Ollama, llama.cpp, LM Studio, vLLM)
#   model: qwen2.5-coder:14b # required for local-ai
#   wire_api: responses      # responses | chat (only old Codex versions; an optional server key goes in secrets.env as KOI_LOCAL_API_KEY)

billing:
  mode: {billing}            # subscription (your own Claude plan) | api (ANTHROPIC_API_KEY)
  max_parallel: 2            # agents at once; on a subscription more agents only reach the limit sooner
  reserve_for_me: 0.3        # subscription: keep ~30% of each usage window for your own use
  pace: even                 # subscription: even (spread the 5-hour session and the week) | session | week | burst (use it up fast)
  # api mode caps (USD)
  per_ticket_usd: 5
  per_day_usd: 30
  per_month_usd: 400

runner:
  kind: {runner}             # docker (isolated, recommended) | local (runs on this machine, less isolated)
  image: koi-agent:latest    # build with: koi system image build
  tool_versions: latest      # latest: koi updates the agent CLIs in the image weekly, after a check | pinned
  cpus: "2"
  memory: 4g

limits:
  run_timeout_min: 45
  max_attempts: 2
  max_bounces: 3
  max_conflict_retries: 3   # merge conflicts (not counted as bounces) sent back for a rebase before a human is asked
  max_background: 2         # long non-AI commands (tests, git refresh) running at once beside the agents (min 1)
  max_checks: 1             # full checks at once, only for tickets with different files (each uses verify_cpus)
  verify_cpus: ""           # CPUs of the merge verify run ("" = half the machine's cores); pytest uses xdist -n when installed
  max_merging: 2            # more tickets than this waiting in Merging: no new builds until the queue drains
  conflict_resolver: true   # auto-merge conflicts: automatic rules, then a small resolver agent, then the programmer
  max_resolver_runs: 3      # resolver runs per ticket (successes count too); then a conflict needs a human (0 = unlimited)
  plan_ahead: 1             # planned-but-not-started tickets per project; other backlog tickets wait to be planned (re-plans and priority 1/2 are exempt)
  max_same_file: 1          # tickets that may work on the same file at once; the others wait until it merged (CHANGELOG.md never counts)
  learn_turns: true         # size each run's turn cap from past runs (role max_turns is the floor; false = fixed cap)
  max_turns_cap: 0          # highest learned turn cap (0 = 3x the role's max_turns)

git:
  remote: origin
  work_branch: {work_branch}          # agents branch from here and auto-merge lands here (same as release_branch: single-branch)
  release_branch: {release_branch}       # where releases live; koi never merges tickets into it directly when work_branch differs
  release: auto              # auto | manual: koi decides after each merge whether to release (koi release = by hand)
  release_every: 5           # merged tickets that justify a release on their own (0 = off)
  release_idle_blocked_hours: 24  # no open tickets, only ones waiting for you older than this: release (0 = off)
  release_max_wait_days: 3   # finished work with no clear release signal (docs-only, unsure) is released after this many days (0 = never force)
  release_debounce_minutes: 10  # after a merge wait this long (more merges may follow) before a feature_finished/release_every release (0 = off)
  release_ask_model: true    # unclear cases: ask the small model (never releases on a model error)
  push: true                 # push branches that pass review and tests
  auto_merge: {auto_merge}          # merge by itself after review + tests (false: you merge)
  verify_related_first: true # pytest verify: run tests related to the change first (fail fast), the full suite always follows
  open_pr: true              # when not auto-merging: needs GITHUB_TOKEN in {name}.env, else a compare link
  integrate_early: true      # after each merge, merge work_branch into the other in-flight ticket branches
  # conflict_rules:          # generated files: on a merge conflict take the base version and rebuild it
  #   - {{ glob: "docs/api/*.md", command: "make api-docs" }}

commands:                    # how to check, run and deploy the project
  verify: {verify}   # run on the merged code before pushing; empty = skip
  # deploy:                  # environments; the commands run on this machine with your keys, so only you set them
  #   dev:                   # what starts a deploy and what happens when it fails: docs/deploy.md
  #     run: "ssh HOST deploy.sh dev"
  #     after: merge         # merge | release | manual (default)
  #     health: "curl -fsS https://dev.example.org >/dev/null"  # optional, exit 0 = healthy
  #     health_wait_s: 60    # keep trying the health command this long
  #     timeout_min: 15      # limit of `run`

# data:                      # data on another machine; the commands are for this machine with your keys, so only you set them
#   remote:                  # koi fetches it and gives each run its own copy: docs/data.md
#     stats:                 # `run` writes files into the folder $KOI_DATA_DIR
#       run: scp HOST:/srv/app/stats.csv "$KOI_DATA_DIR/"
#       every_hours: 24      # how old the copy may get
#       timeout_min: 15      # limit of `run`

models:                      # koi picks per ticket: small → haiku, medium → sonnet, large → opus
  small: haiku
  medium: sonnet
  large: opus
  escalate_after: 2          # failures before a run moves up a tier; 1 = faster. Last allowed attempt and a stall also move up
  # quality_bias: quality    # cost | balanced | quality: opus for builder, programmer and reviewer on medium and large tickets
  #                          # (balanced: only large; cost: cheapest good-enough model). `koi models` shows the expected cost
  # routing:                 # tier per role and ticket size; a value here wins over quality_bias, e.g.:
  #   programmer: {{ medium: medium }}
  # tools:                   # models of the other agent tools per tier; without it a tool uses its own default model
  #   codex: {{ small: NAME, medium: NAME, large: NAME }}
  # effort:                  # thinking effort: default (Claude's own) | low | medium | high | xhigh | max
  #   programmer: {{ small: low, medium: default, large: default }}
  #   planner: {{ large: high, bug: high }}   # `bug` (planner, builder): bug tickets of any size
  # learning:                # koi learns from its own run history which model is good enough (all optional)
  #   enabled: true          # false = always use the routing above
  #   max_worse: 0.10        # a cheaper model may score this far below the best one (success rate)
  #   min_samples: 5         # judged runs a model needs per (role, complexity, risk) before it counts
  #   explore_rate: 0.1      # chance to try one tier below the default (never on sensitive tickets)
  #   half_life_days: 30     # older runs count half as much every N days
  #   damage_weight: 1       # how much reverts, later bugs and deleted tests lower a good run (0 = ignore)

brain:                       # project brain: short markdown notes agents read first (Obsidian-friendly)
  enabled: true
  # path: ~/Obsidian/{name}  # default: projects/{name}/brain under KOI_HOME
  # append_only: [Decisions.md, Log.md]  # notes agents only add lines to (never replaced)
  # skeleton: true         # code outlines per area (no AI) for planners; kept fresh while koi is paused

# knowledge:                 # notes from outside the repo that agents read first (copies; docs/knowledge.md)
#   sources:
#     - {{ path: ~/vault/{name}, read_first: [Agent Brief.md] }}

# proof:                    # run the change like a user before review
#   mode: require            # require | warn | off
#   run_command: ""          # how a user runs the product, e.g. koi --help
#   url: ""                  # page to screenshot once run_command serves it

telegram:
  chat_ids: []               # your chat id(s); bot token goes in secrets.env as TELEGRAM_BOT_TOKEN

# workflow: standard         # default: lean (builder + diff review); standard = planner to tester pipeline
# sweep:                     # test sweeps while paused (on by default)
#   enabled: false           # false = never sweep
# runs:                      # folders of agent runs (transcripts, agent output)
#   keep_days: 90            # deleted this many days after the run; 0 = keep forever
# lane:                      # solo lane for small, normal-risk tickets (on by default)
#   solo: false              # false = every ticket goes through the reviewer
# auto_ideas:                # tickets koi files itself ("koi-autogenerated: ...")
#   enabled: false           # false = never file any (on by default)
#   max_open: 10             # stop filing while this many are open
#   max_per_day: 5
#   outcome_streak: 3        # alert after this many unverified/skipped/failed routine outcomes in a row

# roles:                     # override models, limits or tools per role
#   programmer: {{ model: opus, max_parallel: 1 }}
"""
