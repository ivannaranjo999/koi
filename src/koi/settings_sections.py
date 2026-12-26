"""The tables of settings: type, group, help and limits of every key, the secrets, and which keys are special
(need a restart, owner only, project only). Add a new setting here; defaults come from the dataclasses in config.py."""

from __future__ import annotations

from koi import config as config_mod, deploy_config, executors, local_ai, quality_bias, remote_data_config

# key -> (type, group, help, extra) for every plain dataclass field; defaults come from the dataclass
_GLOBAL = {
    "max_agents_total": ("int", "limits", "optional cap on agents at once across ALL projects; unset = no cap",
                         {"min": 1, "nullable": True}),
    "projects_root": ("path", "general", "where `koi project new` creates repositories", {}),
    "new_project_tool": ("enum", "general", "AI tool that `koi init`, `koi project add`, `koi project new` and the dashboard's forms propose, and take when they "
                         "do not ask; empty = the one found on this machine, claude first. Existing projects keep their `tool`",
                         {"choices": ("", *executors.project_names())}),
    "dashboard": ("bool", "general", "start the dashboard container with `koi up`", {}),
    "dashboard_port": ("int", "general", "port of the web dashboard", {"min": 1, "max": 65535}),
    "dashboard_image": ("str", "general", "Docker image of the dashboard", {}),
    "dashboard_lan": ("bool", "general", "also serve the dashboard on this machine's private LAN addresses (pairing needed)", {}),
    "dashboard_lan_bind": ("str", "general", "private IP to serve on; empty = detect automatically (never 0.0.0.0 or public)", {}),
    "dashboard_lan_hostname": ("str", "general", "optional extra name for the LAN dashboard, e.g. mypc.local", {}),
    "dashboard_device_days": ("int", "general", "days a paired device stays signed in", {"min": 1, "max": 365}),
    "tick_seconds": ("int", "limits", "seconds between supervisor ticks", {"min": 1}),
    "backup_keep": ("int", "general", "how many daily backups of settings, boards and brains stay in state/backups; 0 = make none", {"min": 0}),
    "backup_secrets": ("bool", "general", "also put the .env files with your tokens into the backups (readable by you only)", {}),
    "home_max_gb": ("float", "general", "when ~/.koi is bigger than this many GB, delete the oldest run folders of done and dropped tickets; "
                    "0 = no limit", {"min": 0}),
}

_SECTIONS: dict[str, tuple[type, dict[str, tuple]]] = {
    "billing": (config_mod.BillingConfig, {
        "mode": ("enum", "billing", "subscription (your Claude plan) or api (ANTHROPIC_API_KEY)",
                 {"choices": ("subscription", "api")}),
        "max_parallel": ("int", "billing", "agents at once for this project", {"min": 1}),
        "reserve_for_me": ("float", "billing", "subscription: share of each usage window kept for you."
                           " At this line no agent starts and koi stops the running ones; their work is saved and goes on after the reset",
                           {"min": 0, "max": 1}),
        "pace": ("enum", "billing", "subscription: even spreads the 5-hour session and the week, session or week paces only that one, burst uses it as fast as possible",
                 {"choices": ("even", "session", "week", "burst")}),
        "pace_week_full": ("float", "billing", "pocket money for 7 days: full speed while the week's usage is at most this many points ahead of the days that have passed (0.05 = 5 points)",
                           {"min": 0, "max": 1}),
        "pace_week_slow": ("float", "billing", "pocket money for 7 days: 1 agent while usage is up to this many points ahead (at least the full-speed value); further ahead koi waits until the week catches up",
                           {"min": 0, "max": 1}),
        "pace_resume_margin": ("float", "billing", "points (2 = 2 points): after a pause for the pace of the session or the week koi goes on only when usage is this far under the limit where it paused, so it works longer at a time; 0 = go on right at the limit",
                               {"min": 0, "max": 100}),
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
        "image": ("str", "runner", "agent image (build with `koi system image build`)", {}),
        "cpus": ("str", "runner", "CPU limit of an agent container (docker --cpus)", {}),
        "memory": ("str", "runner", "memory limit of an agent container (docker --memory)", {}),
        "tool_versions": ("enum", "runner", "latest: once a week koi puts the newest agent CLIs (Claude Code, codex, copilot, gemini) into the image, "
                          "after a check; pinned: the versions koi ships", {"choices": ("latest", "pinned")}),
        "tool_check_paid": ("bool", "runner", "the check of a tool update may send its tiny prompts also where they cost "
                            "money (api billing, codex, gemini) or use your plan's premium requests (copilot); off: there it only checks that the tool starts", {}),
        "mounts": ("list", "runner", "real data agents may use: paths (`/data/x.db`) or `{path, mode}` with mode "
                   "snapshot (default, a per-run copy), ro or rw; secret paths are refused. Unset = not decided; "
                   "`[]` = none. See docs/data.md", {}),
        "mount_copy_max_mb": ("int", "runner", "largest path (MB) copied per run; bigger ones are mounted read-only",
                              {"min": 0}),
        "mounts_rw": ("bool", "runner", "allow `rw` entries in runner.mounts (per project only; off: rw becomes ro)", {}),
        "package_cache_gb": ("float", "runner", "pip and npm downloads that the agent runs of a project share, so each run "
                             "does not download them again; koi keeps the folder under this size (GB); 0 = no cache", {"min": 0}),
        "app_command": ("str", "runner", "shell command that starts the project's app inside the agent container before "
                        "each agent run (docker only; empty = none). See docs/data.md", {}),
        "app_url": ("str", "runner", "where that app answers inside the container, e.g. `http://localhost:3000`", {}),
    }),
    "limits": (config_mod.LimitsConfig, {
        "run_timeout_min": ("int", "limits", "minutes before a run is stopped", {"min": 1}),
        "warn_quiet_min": ("int", "limits", "warn when a running agent has written nothing for this many minutes; "
                           "koi does not stop it (0 = off)", {"min": 0}),
        "warn_no_change_min": ("int", "limits", "warn when a running agent that writes code has changed no file for this "
                               "many minutes; koi does not stop it (0 = off)", {"min": 0}),
        "max_attempts": ("int", "limits", "failed runs per stage before a human is asked", {"min": 1}),
        "max_bounces": ("int", "limits", "review/test rejections before re-planning", {"min": 0}),
        "max_conflict_retries": ("int", "limits", "merge conflicts sent back for a rebase before a human is asked",
                                 {"min": 0}),
        "learn_turns": ("bool", "limits", "size each run's turn cap from past runs of the same role and complexity "
                        "(the role's max_turns is the floor); off = fixed cap", {}),
        "max_turns_cap": ("int", "limits", "highest learned turn cap (0 = 3x the role's max_turns)", {"min": 0}),
        "max_background": ("int", "limits", "non-AI commands (tests, rule commands) running at once in the background "
                           "(merges are always tested one at a time)",
                           {"min": 1}),
        "max_checks": ("int", "limits", "full checks (after the tester) running at once; the others wait their turn "
                       "without AI. Above 1 only tickets with different files are checked side by side. Each uses verify_cpus; "
                       "several at once slow each other down until they time out",
                       {"min": 1}),
        "verify_cpus": ("str", "limits", "CPUs of the merge verify run (empty: half the machine's cores); pytest "
                        "commands use xdist -n when installed", {}),
        "max_merging": ("int", "limits", "tickets waiting in Merging above which no new programmer/uiux run starts "
                        "(finish before starting)", {"min": 0}),
        "conflict_resolver": ("bool", "limits", "on a merge conflict try automatic rules, then a small resolver agent, "
                              "before the programmer", {}),
        "max_resolver_runs": ("int", "limits", "conflict resolver runs per ticket, successful ones included, never "
                              "reset; at the limit the ticket merges first without a resolver and a remaining "
                              "conflict goes to a human (0 = unlimited)", {"min": 0}),
        "max_replans": ("int", "limits", "times the planner re-plans a stuck ticket before a human is asked",
                        {"min": 0}),
        "plan_ahead": ("int", "limits", "planned-but-not-started tickets per project", {"min": 1}),
        "max_same_file": ("int", "limits", "most in-flight tickets that may touch the same file; new projects get 1", {"min": 1}),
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
        "release_idle_blocked_hours": ("float", "git", "release when no tickets are open and only ones waiting for "
                                      "you (needs_human, approval gates) older than this many hours remain (0 = off)", {"min": 0}),
        "release_max_wait_days": ("float", "git", "release finished work anyway after it waited this many days without a "
                                  "clear release signal (docs-only or unclear; 0 = never force)", {"min": 0}),
        "release_debounce_minutes": ("float", "git", "after a merge wait this many minutes before a finished-feature "
                                     "or release_every release, so a burst of merges ships once (0 = no wait)",
                                     {"min": 0}),
        "release_ask_model": ("bool", "git", "unclear cases: ask the small model whether to release", {}),
        "push": ("bool", "git", "push branches that pass review and tests", {}),
        "open_pr": ("bool", "git", "open a PR when GITHUB_TOKEN is set (only when auto_merge is off)", {}),
        "auto_merge": ("bool", "git", "merge by itself once review and tests pass", {}),
        "verify_command": ("str", "commands", "run on the merged code before pushing (null: skip)", {"nullable": True}),
        "co_author": ("str", "git", "Co-authored-by credit on commits: \"Name <email>\" (e.g. a GitHub noreply address) "
                      "instead of the requester's git identity, or off for none (null: the requester)",
                      {"nullable": True}),
        "commit_identity": ("enum", "git", "who authors commits: human-author (the requester or git.co_author authors, "
                            "koi is co-author), koi-author (koi authors, requester co-authors), off (no credit)",
                            {"choices": ("human-author", "koi-author", "off")}),
        "verify_related_first": ("bool", "git", "pytest verify: run the tests related to the change first (a failure "
                                 "stops at once); the full suite always follows; with more than 10 related files "
                                 "only the full suite", {}),
        "verify_timeout_min": ("int", "git", "minutes the verify command may run", {"min": 1}),
        "check_command": ("str", "commands", "full check koi runs once on the ticket branch after the tester passes, "
                          "without AI (empty: auto, `koi ci-check` when the repo has CI, else commands.verify; off: none; merge skips its verify only when the check ran it)", {}),
        "check_timeout_min": ("int", "git", "minutes the check may run (0: verify_timeout_min)", {"min": 0}),
        "delete_merged_branch": ("bool", "git", "delete a ticket branch after it is merged", {}),
        "self_update": ("bool", "git", "this project is koi itself: pull and restart after merging", {}),
        "integrate_early": ("bool", "git", "after each merge, merge the work branch into in-flight branches", {}),
    }),
    "models": (config_mod.ModelsConfig, {
        "small": ("str", "models", "Claude model of the small tier", {}),
        "medium": ("str", "models", "Claude model of the medium tier", {}),
        "large": ("str", "models", "Claude model of the large tier", {}),
        "default_complexity": ("enum", "models", "complexity of tickets the planner has not rated",
                               {"choices": config_mod.TIERS}),
        "escalate": ("bool", "models", "failed attempts or rejections move the next run up a tier", {}),
        "escalate_after": ("int", "models", "failures per tier step (1: one tier up per failure); the last allowed attempt always runs one tier up, and a stall (out of turns, no progress) moves the next run one tier up", {"min": 1}),
        "quality_bias": ("enum", "models", "where code is written and reviewed (builder, programmer, reviewer), cost: cheapest "
                         "good-enough model; balanced: the large tier on large tickets; quality: also on medium tickets. "
                         "`koi models` shows the expected cost", {"choices": quality_bias.BIASES}),
    }),
    "brain": (config_mod.BrainConfig, {
        "enabled": ("bool", "brain", "give agents the project brain and update it after merges", {}),
        "path": ("path", "brain", "where the notes live (null: projects/<n>/brain)", {"nullable": True}),
        "max_note_lines": ("int", "brain", "longer notes are split into an index and sub-notes", {"min": 1}),
        "max_context_bytes": ("int", "brain", "area notes stop being added to a run's context past this size",
                              {"min": 0}),
        "append_only": ("list_str", "brain", "notes agents only add lines to", {}),
        "skeleton": ("bool", "brain", "give agents code outlines per ticket area and refresh them while paused", {}),
    }),
    "knowledge": (config_mod.KnowledgeConfig, {
        "sources": ("list", "knowledge", "notes from outside the repo that agents read first: paths (`~/notes/style.md`) or "
                    "`{path, read_first}` with files of that folder to read before the work. Each run gets its own copy of "
                    "the text notes; the originals never change. See docs/knowledge.md", {}),
    }),
    "code": (config_mod.CodeConfig, {
        "max_file_lines": ("int", "code", "files a ticket grows past this get a note for the reviewer (0 = off)", {"min": 0}),
        "max_test_file_lines": ("int", "code", "the same limit for test files (0 = no limit)", {"min": 0}),
        "max_unrelated_lines": ("int", "code", "a diff that removes this many lines outside the files the plan named goes back before review (0 = off)", {"min": 0}),
        "size_exclude": ("list_str", "code", "globs the size check ignores (lockfiles, vendored code, markdown, json, ...)", {}),
    }),
    "proof": (config_mod.ProofConfig, {
        "mode": ("enum", "proof", "how strict the review gate is: require, warn or off",
                 {"choices": config_mod.PROOF_MODES}),
        "run_command": ("str", "proof", "how a user runs the product (agents use it to produce proof)", {}),
        "url": ("str", "proof", "page to screenshot once run_command serves it", {}),
    }),
    "mcp": (config_mod.McpConfig, {
        "servers": ("map", "mcp", "MCP servers by name (stdio: command + args; http/sse: url; env, secret_env = variable "
                    "NAMES, headers, secret_headers = header -> variable NAME, description, enabled, "
                    "writes_outside_repo, approved_stages). A workflow stage uses them with `mcp:`; secret values "
                    "stay in the .env files. A project's entry for a server name overrides the machine-wide one. "
                    "Edit with `koi config edit`", {}),
        "health_interval_min": ("int", "mcp", "background MCP health check every N minutes (0 = none)", {"min": 0}),
        "health_cache_s": ("int", "mcp", "a health result younger than this many seconds is reused", {"min": 0}),
        "health_timeout_s": ("int", "mcp", "seconds before a health check of one server gives up", {"min": 1}),
        "health_slow_ms": ("int", "mcp", "answers slower than this many ms count as slow", {"min": 0}),
        "health_on_down": ("enum", "mcp", "a stage whose MCP server is down waits or fails", {"choices": ("wait", "fail")}),
    }),
    "skills": (config_mod.SkillsConfig, {
        "roles": ("map", "skills", "skills per role: `<role>: [skill names]`; names are folders in "
                  "config/skills/. Copied into each run's ctx/skills/ and listed in its prompt. A workflow stage's "
                  "`skills:` overrides this (`[]` = none); a project's list for a role replaces the machine-wide one", {}),
        "design_guide": ("bool", "skills", "put a design guide (Anthropic's `frontend-design`, or your own skill of that "
                         "name) in the prompt of builder, programmer and uiux runs whose ticket changes a user "
                         "interface; about 2,300 tokens per run", {}),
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
    "auto_ideas": (config_mod.AutoIdeasConfig, {
        "enabled": ("bool", "auto_ideas", "koi files `koi-autogenerated: ` tickets (requested_by koi) for what it finds, e.g. "
                    "failing sweeps (no AI tokens); false files none", {}),
        "max_open": ("int", "auto_ideas", "no new autogenerated ticket while this many are open", {"min": 0}),
        "max_per_day": ("int", "auto_ideas", "most autogenerated tickets filed per day", {"min": 0}),
        "outcome_streak": ("int", "auto_ideas", "this many unverified/skipped/failed outcomes of one routine in a row "
                           "(e.g. the full check: CI parity not verified) raise a health alert; a success clears it", {"min": 1}),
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
    "planner": (config_mod.PlannerConfig, {
        "questions": ("enum", "planner", "may planner questions hold a ticket: auto (the planner decides per question), "
                      "never_wait (work starts on the default answer), always_wait (work waits for your answer)",
                      {"choices": config_mod.QUESTION_MODES}),
    }),
    "jobs": (config_mod.JobsConfig, {
        "enabled": ("bool", "jobs", "run idle jobs (no AI tokens) when nothing better is going on; set it machine-wide under defaults:", {}),
        "disabled": ("list_str", "jobs", "names of idle jobs that never run", {}),
    }),
    "runs": (config_mod.RunsConfig, {
        "keep_days": ("int", "runs", "delete the folder of a run (transcript, agent output) this many days after it ended; "
                      "costs and statistics stay; 0 = keep forever", {"min": 0}),
    }),
    "architecture_review": (config_mod.ArchitectureReviewConfig, {
        "enabled": ("bool", "architecture_review", "once a week one strong-model run looks at the whole code (the same thing "
                    "built twice, growing files) and files at most one cleanup ticket; uses tokens; false turns it off", {}),
    }),
    "telegram": (config_mod.TelegramConfig, {
        "chat_ids": ("list_int", "notifications", "Telegram chats koi answers and notifies", {}),
    }),
}

_SECTIONS["local"] = local_ai.SETTINGS

_ROLE_FIELDS = {
    "model": ("str", "models", "auto (pick by ticket complexity) or a fixed model for this role, e.g. opus", {}),
    "max_parallel": ("int", "limits", "agents of this role at once", {"min": 0}),
    "max_turns": ("int", "limits", "most agent turns per run of this role", {"min": 1}),
}

_SECRETS = {
    "ANTHROPIC_API_KEY": ("billing", "API key for billing.mode api"),
    "CLAUDE_CODE_OAUTH_TOKEN": ("billing", "subscription token from `claude setup-token`"),
    "OPENAI_API_KEY": ("billing", "OpenAI API key for codex runs (or log in with `codex login` on the host)"),
    "COPILOT_GITHUB_TOKEN": ("billing", "GitHub token for copilot runs (fine-grained, permission \"Copilot Requests\"); "
                             "GITHUB_TOKEN is never used for them"),
    "GEMINI_API_KEY": ("billing", "Gemini API key for gemini runs (or run `gemini` once on the host and choose Login with Google)"),
    local_ai.KEY_ENV: ("local", "optional key of the local AI server (`local.base_url`); Ollama needs none"),
    "GITHUB_TOKEN": ("git", "opens pull requests and mirrors issues (fine-grained, this repo only: pull requests and issues write)"),
    "GITEA_TOKEN": ("issues", "issue mirror on Gitea/Forgejo (scope: write:issue on this repo only)"),
    "GITLAB_TOKEN": ("issues", "issue mirror on GitLab (scope: api, project access token of this repo)"),
    "TELEGRAM_BOT_TOKEN": ("notifications", "token of your Telegram bot"),
}


RESTART_KEYS = {"project.repo", "runner.kind"}  # project settings koi fixes at start
LIVE_GLOBAL = {"backup_keep", "backup_secrets", "home_max_gb"}  # machine-wide settings a job reads each time it runs
# settings whose commands run on the host with the owner's keys: only `koi config edit` writes them, never an agent's
# proposal or the dashboard. key -> module with KEY, REFUSAL, parse and lines
OWNER_ONLY = {m.KEY: m for m in (deploy_config, remote_data_config)}
PROJECT_ONLY = {"project.repo", "project.enabled", "runner.kind", "runner.mounts_rw", *OWNER_ONLY}  # never written machine-wide
