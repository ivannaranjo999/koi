"""The sections of a project yaml as dataclasses: every key with its default, and the values an enum key may have.

`models:` is in config_models.py, `roles:` in role_defaults.py; checks that need more than one key are in
config_builders.py. Callers import these names from config.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from koi import mcp as mcp_mod


@dataclass
class BillingConfig:
    mode: str = "subscription"  # subscription | api
    max_parallel: int = 2
    reserve_for_me: float = 0.3  # subscription: share of each limit window left for interactive use
    pace: str = "even"  # subscription: even (session and week) | session | week | burst (use it as fast as possible)
    pace_week_full: float = 0.05  # subscription: full speed while the week is at most this far ahead of its elapsed share
    pace_week_slow: float = 0.10  # ...1 agent up to this far ahead (total), wait beyond
    pace_resume_margin: float = 2  # subscription: a paused session or week goes on this many points under its limit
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
    tool_check_paid: bool = False  # tool_update may send its test prompts also where a prompt costs money or uses your quota (api billing, codex, copilot, gemini)
    package_cache_gb: float = 5  # pip and npm downloads the runs of a project share, kept under this size (GB); 0 = off
    app_command: str = ""  # shell, run from the repo before the agent (docker only); "" = no app
    app_url: str = ""  # where the app answers inside the container, e.g. http://localhost:3000


@dataclass
class LimitsConfig:
    run_timeout_min: int = 45
    warn_quiet_min: int = 10  # warn when a running agent wrote nothing for this long (0 = off)
    warn_no_change_min: int = 20  # warn when an agent that writes code changed no file for this long (0 = off)
    max_attempts: int = 2  # failed runs per stage before asking a human
    max_bounces: int = 3  # review/test rejections before re-planning
    max_conflict_retries: int = 3  # merge conflicts sent back to a rebase before a human is asked (not bounces)
    max_background: int = 2  # non-AI commands (tests, rule commands) that may run at once in the background pool
    max_checks: int = 1  # full checks at once (only for tickets with different files); the others wait (no AI)
    verify_cpus: str = ""  # CPUs of the merge verify container ("" = half the machine's cores, min 1)
    max_merging: int = 2  # more tickets than this waiting in Merging hold new programmer/uiux starts (finish before starting)
    conflict_resolver: bool = True  # at merge time: auto rules, then a small resolver agent, before the programmer
    max_resolver_runs: int = 3  # resolver runs per ticket (any outcome but an AI service outage, never reset); then it merges without one (0 = unlimited)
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
