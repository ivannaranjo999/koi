"""The settings table of docs/settings.md: the groups, what most people change first, and one short line per setting
(`koi describe config KEY` has the long text). Every setting or family is listed here exactly once."""

from __future__ import annotations

from koi.settings_registry import REGISTRY
from koi.settings_schema import Setting
from koi.settings_text import show

GROUPS: dict[str, dict[str, str]] = {
    "Most changed": {
        "commands.verify": "test command run on the merged code before pushing; null: skip",
        "billing.mode": "`subscription` (your Claude plan) or `api` (API key)",
        "billing.max_parallel": "agents at once for this project",
        "billing.reserve_for_me": "share of each usage window kept for you; whole computer only",
        "billing.pace": "use of the usage windows: `even`, `session`, `week` or `burst`; whole computer only",
        "git.auto_merge": "merge by itself once review and tests pass",
        "git.release": "`auto`: koi decides when to release; `manual`: `koi create release`",
        "models.quality_bias": "`cost`, `balanced` or `quality`: when the large model writes and reviews",
        "tool": "agent tool that runs the roles: `claude`, `codex`, `copilot`, `gemini`, `local-ai`",
        "runner.mounts": "real data agents may use ([data](data.md))",
    },
    "Git and commands": {
        "git.work_branch": "agents branch from here and merges land here; null: the release branch",
        "git.release_branch": "where releases live; null: `main`",
        "git.version_scheme": "`semantic`: changelog words pick the version; `linux`: ticket kinds do "
                              "([releases](merging.md#version-numbers))",
        "git.remote": "git remote koi pushes to",
        "git.push": "push branches that pass review and tests",
        "git.co_author": "author of tickets without a requester: `Name <email>`, null (git user) or `off`",
        "git.verify_timeout_min": "minutes the test command may run",
        "git.self_update": "the project is koi itself: restart after a merge",
        "commands.deploy": "deploy commands per environment ([deploys](deploy.md))",
    },
    "Models and billing": {
        "models.small": "Claude model of the small tier",
        "models.medium": "Claude model of the medium tier",
        "models.large": "Claude model of the large tier",
        "models.tools.<tool>.<tier>": "models of the other agent tools ([executors](executors.md#models-per-agent-tool))",
        "roles.<role>.model": "`auto` or a fixed model for one role",
        "fallback_tool": "tool for small tickets while the usage of `tool` is used up; empty: off",
        "tool_limits": "runs per day for tools other than claude: `<tool>: {runs_per_day: N}`",
        "billing.per_ticket_usd": "api mode: cap per ticket (USD)",
        "billing.per_day_usd": "api mode: cap per day (USD)",
        "billing.per_month_usd": "api mode: cap per month (USD)",
        "local.base_url": "OpenAI-compatible server of `local-ai` ([local AI](local-ai.md))",
        "local.model": "model of that server",
    },
    "Runner and limits": {
        "runner.kind": "`docker` (isolated) or `local` (on this computer)",
        "runner.image": "agent image",
        "runner.tool_versions": "agent CLIs in the image: `latest` (weekly update) or `pinned`",
        "runner.cpus": "CPU limit of an agent container",
        "runner.memory": "memory limit of an agent container",
        "runner.app_command": "starts your app inside the container before a run",
        "runner.app_url": "where that app answers inside the container",
        "runner.mount_copy_max_mb": "largest data path (MB) copied per run; bigger ones are read-only",
        "runner.package_cache_gb": "shared pip and npm downloads (GB); 0: none",
        "limits.run_timeout_min": "minutes before a run is stopped",
        "limits.verify_cpus": "CPUs of the merge test run; empty: half the cores",
        "limits.max_same_file": "tickets that may work on the same file at once",
    },
    "What agents read and may use": {
        "brain.enabled": "project notes agents read first and update",
        "brain.path": "folder of those notes; null: inside `~/.koi`",
        "knowledge.sources": "your own notes agents read ([knowledge](knowledge.md))",
        "data.remote": "commands that fetch data from another machine ([data](data.md#data-on-another-machine))",
        "mcp.servers": "MCP servers agents may use ([MCP](mcp.md))",
        "skills.roles": "skills per role ([skills](roles.md#skills))",
        "proof.mode": "proof before review: `require`, `warn` or `off`",
        "proof.run_command": "how a user runs the product",
        "proof.url": "page to screenshot",
        "code.small_changes": "existing project: small changes only",
        "code.max_file_lines": "reviewer is told about files that grow past this; 0: off",
        "code.size_exclude": "files the size check ignores",
    },
    "Routines": {
        "sweep.enabled": "test the branches while koi is paused ([routines](routines.md#test-sweeps-while-paused))",
        "auto_ideas.enabled": "koi files tickets about what it finds ([routines](routines.md#autogenerated-ideas))",
        "architecture_review.enabled": "weekly review of the whole code (uses tokens)",
        "jobs.disabled": "idle jobs that never run ([routines](routines.md))",
        "runs.keep_days": "days a run folder is kept; 0: forever",
        "project.enabled": "false: koi starts nothing for this project",
        "project.repo": "the git repository (required)",
    },
    "This computer (`koi.yaml`)": {
        "max_agents_total": "agents at once across all projects; null: no cap",
        "projects_root": "where `koi create project` makes repositories",
        "new_project_tool": "agent tool of new projects; empty: the one found",
        "dashboard": "start the dashboard with `koi up`",
        "dashboard_port": "port of the dashboard",
        "dashboard_lan": "also serve it on your private network (phone)",
        "dashboard_lan_bind": "private IP to serve on; empty: detect",
        "dashboard_lan_hostname": "extra name for it, e.g. `mypc.local`",
        "backup_secrets": "put the `.env` files into the backups (no restart needed)",
        "kai.model": "Claude model of kAI, the assistant",
    },
    "Secrets (`.env` files)": {
        "CLAUDE_CODE_OAUTH_TOKEN": "subscription token from `claude setup-token`",
        "ANTHROPIC_API_KEY": "Claude in `api` mode",
        "OPENAI_API_KEY": "codex runs",
        "COPILOT_GITHUB_TOKEN": "copilot runs",
        "GEMINI_API_KEY": "gemini runs",
        "KOI_LOCAL_API_KEY": "key of the local AI server, if it needs one",
        "GITHUB_TOKEN": "pull requests and test results (project file only)",
    },
}


def _default_cell(members: list[Setting]) -> str:
    if members[0].secret:
        return "—"
    if members[0].key == "project.repo":
        return "(required)"
    values = {show(m.default) for m in members}
    return f"`{values.pop()}`" if len(values) == 1 else "per role"


def markdown() -> str:
    """The table for docs/settings.md (setting | default | what it does), a bold row before each group."""
    names: dict[str, list[Setting]] = {}
    for s in REGISTRY.values():
        names.setdefault(s.family or s.key, []).append(s)
    lines = ["| setting | default | what it does |", "|---|---|---|"]
    for title, rows in GROUPS.items():
        lines.append(f"| **{title}** | | |")
        lines += [f"| `{key}` | {_default_cell(names[key])} | {text} |" for key, text in rows.items()]
    return "\n".join(lines) + "\n"
