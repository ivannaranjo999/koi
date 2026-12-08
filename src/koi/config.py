"""Project configuration: ~/.koi/<project>/koi.yaml plus secrets from the environment or .env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

ROLES = ("planner", "programmer", "uiux", "reviewer", "tester")

# Secrets are only ever read from the environment (or the project's .env file).
SECRET_NAMES = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN")


def koi_home() -> Path:
    return Path(os.environ.get("KOI_HOME", Path.home() / ".koi")).expanduser()


@dataclass
class RoleConfig:
    model: str = "sonnet"
    max_parallel: int = 1
    max_turns: int = 60
    tools: list[str] = field(default_factory=list)


DEFAULT_ROLES: dict[str, RoleConfig] = {
    "planner": RoleConfig("opus", 1, 40, ["Read", "Glob", "Grep", "Write", "Bash(git log:*)", "Bash(git show:*)", "Bash(ls:*)"]),
    "programmer": RoleConfig("sonnet", 2, 80, ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    "uiux": RoleConfig("sonnet", 1, 80, ["Read", "Glob", "Grep", "Edit", "Write", "Bash"]),
    "reviewer": RoleConfig("sonnet", 2, 30, ["Read", "Glob", "Grep", "Write", "Bash(git log:*)", "Bash(git show:*)", "Bash(git diff:*)"]),
    "tester": RoleConfig("sonnet", 1, 50, ["Read", "Glob", "Grep", "Write", "Bash"]),
}


@dataclass
class BillingConfig:
    mode: str = "subscription"  # subscription | api
    max_parallel: int = 2
    reserve_for_me: float = 0.3  # subscription: share of each limit window left for interactive use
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


@dataclass
class LimitsConfig:
    run_timeout_min: int = 45
    max_attempts: int = 2  # failed runs per stage before asking a human
    max_bounces: int = 3  # review/test rejections before asking a human
    tick_seconds: int = 5
    remote_sync_minutes: int = 5


@dataclass
class GitConfig:
    remote: str = "origin"
    base_branch: str = "main"
    push: bool = True  # push ready branches to the remote
    open_pr: bool = True  # open a PR when GITHUB_TOKEN is set


@dataclass
class TelegramConfig:
    chat_ids: list[int] = field(default_factory=list)


@dataclass
class Config:
    name: str
    repo: Path
    dir: Path
    billing: BillingConfig = field(default_factory=BillingConfig)
    runner: RunnerConfig = field(default_factory=RunnerConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    git: GitConfig = field(default_factory=GitConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    roles: dict[str, RoleConfig] = field(default_factory=lambda: {k: RoleConfig(**vars(v)) for k, v in DEFAULT_ROLES.items()})

    @property
    def board_dir(self) -> Path:
        return self.dir / "board"

    @property
    def runs_dir(self) -> Path:
        return self.dir / "runs"

    @property
    def db_path(self) -> Path:
        return self.dir / "koi.db"

    @property
    def pid_path(self) -> Path:
        return self.dir / "koi.pid"

    @property
    def roles_dir(self) -> Path:
        """Optional per-project role prompt overrides."""
        return self.dir / "roles"


def _build(cls, data: dict[str, Any] | None):
    data = data or {}
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown {cls.__name__} keys: {', '.join(sorted(unknown))}")
    return cls(**data)


def load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines; never overrides variables already set."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if value:  # an empty `KEY=` placeholder must not set an empty variable
            os.environ.setdefault(key, value)


def load(project_dir: Path) -> Config:
    raw = yaml.safe_load((project_dir / "koi.yaml").read_text()) or {}
    proj = raw.get("project", {})
    roles = {k: RoleConfig(**vars(v)) for k, v in DEFAULT_ROLES.items()}
    for name, overrides in (raw.get("roles") or {}).items():
        base = vars(roles.get(name, RoleConfig()))
        roles[name] = _build(RoleConfig, {**base, **(overrides or {})})
    cfg = Config(
        name=proj.get("name", project_dir.name),
        repo=Path(proj["repo"]).expanduser(),
        dir=project_dir,
        billing=_build(BillingConfig, raw.get("billing")),
        runner=_build(RunnerConfig, raw.get("runner")),
        limits=_build(LimitsConfig, raw.get("limits")),
        git=_build(GitConfig, raw.get("git")),
        telegram=_build(TelegramConfig, raw.get("telegram")),
        roles=roles,
    )
    if cfg.billing.mode not in ("subscription", "api"):
        raise ValueError("billing.mode must be 'subscription' or 'api'")
    if cfg.runner.kind not in ("docker", "local"):
        raise ValueError("runner.kind must be 'docker' or 'local'")
    load_dotenv(project_dir / ".env")
    return cfg


def projects() -> list[Path]:
    home = koi_home()
    if not home.exists():
        return []
    return sorted(p for p in home.iterdir() if (p / "koi.yaml").exists())


def find_project(name: str | None = None, cwd: Path | None = None) -> Config:
    """Pick a project by name, by KOI_PROJECT, by the repo containing cwd, or the only one there is."""
    name = name or os.environ.get("KOI_PROJECT")
    all_projects = projects()
    if name:
        path = koi_home() / name
        if not (path / "koi.yaml").exists():
            raise SystemExit(f"koi: no project named {name!r} (run `koi init`)")
        return load(path)
    cwd = (cwd or Path.cwd()).resolve()
    for path in all_projects:
        cfg = load(path)
        if cwd == cfg.repo.resolve() or cfg.repo.resolve() in cwd.parents:
            return cfg
    if len(all_projects) == 1:
        return load(all_projects[0])
    if not all_projects:
        raise SystemExit("koi: no projects yet. Run `koi init` inside a git repository.")
    raise SystemExit("koi: several projects exist; pass -p NAME or run inside the project's repo.")


TEMPLATE = """\
# koi project configuration. Secrets go in .env next to this file, never here.
project:
  name: {name}
  repo: {repo}

billing:
  mode: {billing}            # subscription (your own Claude plan) | api (ANTHROPIC_API_KEY)
  max_parallel: 2            # agents at once; on a subscription more agents only reach the limit sooner
  reserve_for_me: 0.3        # subscription: keep ~30% of each usage window for your own use
  # api mode caps (USD)
  per_ticket_usd: 5
  per_day_usd: 30
  per_month_usd: 400

runner:
  kind: {runner}             # docker (isolated, recommended) | local (runs on this machine, less isolated)
  image: koi-agent:latest    # build with: koi image build
  cpus: "2"
  memory: 4g

limits:
  run_timeout_min: 45
  max_attempts: 2
  max_bounces: 3

git:
  remote: origin
  base_branch: main
  push: true                 # push branches that pass review and tests
  open_pr: true              # needs GITHUB_TOKEN in .env; otherwise koi sends a compare link

telegram:
  chat_ids: []               # your chat id(s); bot token goes in .env as TELEGRAM_BOT_TOKEN

# roles:                     # override models, limits or tools per role
#   programmer: {{ model: opus, max_parallel: 1 }}
"""
