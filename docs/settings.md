# Configuration and settings

Every setting has a default that works. `koi get config` shows what differs, `koi describe config KEY` explains one.

## Files

- `~/.koi/config/koi.yaml`: this computer, and `defaults:` for all projects (same shape as a project file).
- `~/.koi/config/projects/<project>.yaml`: one project. It wins over `defaults:`.
- `~/.koi/config/secrets.env` (shared) and `projects/<project>.env` (this project, wins): secrets, mode 600.

More: [MCP servers](mcp.md), [project tools](project-tools.md), [workflow stages](workflow.md#the-pipeline-as-data), [agent tools](executors.md).

## All settings

`koi.yaml` keys have no dot; other keys are in the project file, and most of them also work under `defaults:`. `roles.<role>.model` exists for each role, `models.tools.<tool>.<tier>` for each agent tool except claude.

<!-- settings:start -->
| setting | default | what it does |
|---|---|---|
| **Most changed** | | |
| `commands.verify` | `null` | test command run on the merged code before pushing; null: skip |
| `billing.mode` | `subscription` | `subscription` (your Claude plan) or `api` (API key) |
| `billing.max_parallel` | `2` | agents at once for this project |
| `billing.reserve_for_me` | `0.3` | share of each usage window kept for you; whole computer only |
| `billing.pace` | `even` | use of the usage windows: `even`, `session`, `week` or `burst`; whole computer only |
| `git.auto_merge` | `false` | merge by itself once review and tests pass |
| `git.release` | `auto` | `auto`: koi decides when to release; `manual`: `koi create release` |
| `models.quality_bias` | `balanced` | `cost`, `balanced` or `quality`: when the large model writes and reviews |
| `tool` | `claude` | agent tool that runs the roles: `claude`, `codex`, `copilot`, `gemini`, `local-ai` |
| `runner.mounts` | `null` | real data agents may use ([data](data.md)) |
| **Git and commands** | | |
| `git.work_branch` | `null` | agents branch from here and merges land here; null: the release branch |
| `git.release_branch` | `null` | where releases live; null: `main` |
| `git.version_scheme` | `semantic` | `semantic`: changelog words pick the version; `linux`: ticket kinds do ([releases](merging.md#version-numbers)) |
| `git.remote` | `origin` | git remote koi pushes to |
| `git.push` | `true` | push branches that pass review and tests |
| `git.co_author` | `null` | author of tickets without a requester: `Name <email>`, null (git user) or `off` |
| `git.verify_timeout_min` | `20` | minutes the test command may run |
| `git.self_update` | `false` | the project is koi itself: restart after a merge |
| `commands.deploy` | `{}` | deploy commands per environment ([deploys](deploy.md)) |
| **Models and billing** | | |
| `models.small` | `haiku` | Claude model of the small tier |
| `models.medium` | `sonnet` | Claude model of the medium tier |
| `models.large` | `opus` | Claude model of the large tier |
| `models.tools.<tool>.<tier>` | `""` | models of the other agent tools ([executors](executors.md#models-per-agent-tool)) |
| `roles.<role>.model` | `auto` | `auto` or a fixed model for one role |
| `fallback_tool` | `""` | tool for small tickets while the usage of `tool` is used up; empty: off |
| `tool_limits` | `{}` | runs per day for tools other than claude: `<tool>: {runs_per_day: N}` |
| `billing.per_ticket_usd` | `5.0` | api mode: cap per ticket (USD) |
| `billing.per_day_usd` | `30.0` | api mode: cap per day (USD) |
| `billing.per_month_usd` | `400.0` | api mode: cap per month (USD) |
| `local.base_url` | `http://localhost:11434/v1` | OpenAI-compatible server of `local-ai` ([local AI](local-ai.md)) |
| `local.model` | `""` | model of that server |
| **Runner and limits** | | |
| `runner.kind` | `docker` | `docker` (isolated) or `local` (on this computer) |
| `runner.image` | `koi-agent:latest` | agent image |
| `runner.tool_versions` | `latest` | agent CLIs in the image: `latest` (weekly update) or `pinned` |
| `runner.cpus` | `"2"` | CPU limit of an agent container |
| `runner.memory` | `4g` | memory limit of an agent container |
| `runner.app_command` | `""` | starts your app inside the container before a run |
| `runner.app_url` | `""` | where that app answers inside the container |
| `runner.mount_copy_max_mb` | `500` | largest data path (MB) copied per run; bigger ones are read-only |
| `runner.package_cache_gb` | `5` | shared pip and npm downloads (GB); 0: none |
| `limits.run_timeout_min` | `45` | minutes before a run is stopped |
| `limits.verify_cpus` | `""` | CPUs of the merge test run; empty: half the cores |
| `limits.max_same_file` | `3` | tickets that may work on the same file at once |
| **What agents read and may use** | | |
| `brain.enabled` | `true` | project notes agents read first and update |
| `brain.path` | `null` | folder of those notes; null: inside `~/.koi` |
| `knowledge.sources` | `[]` | your own notes agents read ([knowledge](knowledge.md)) |
| `data.remote` | `{}` | commands that fetch data from another machine ([data](data.md#data-on-another-machine)) |
| `mcp.servers` | `{}` | MCP servers agents may use ([MCP](mcp.md)) |
| `skills.roles` | `{}` | skills per role ([skills](roles.md#skills)) |
| `proof.mode` | `require` | proof before review: `require`, `warn` or `off` |
| `proof.run_command` | `""` | how a user runs the product |
| `proof.url` | `""` | page to screenshot |
| `code.small_changes` | `false` | existing project: small changes only |
| `code.max_file_lines` | `400` | reviewer is told about files that grow past this; 0: off |
| `code.size_exclude` | `["*.lock", "**/*.lock", package-lock.json, "**/package-lock.json", "*.min.*", "**/*.min.*", vendor/**, "**/vendor/**", node_modules/**, dist/**, build/**, "**/migrations/**", "*.md", "**/*.md", "*.json", "**/*.json", "*.csv", "**/*.csv", "*.svg", "**/*.svg"]` | files the size check ignores |
| **Routines** | | |
| `sweep.enabled` | `true` | test the branches while koi is paused ([routines](routines.md#test-sweeps-while-paused)) |
| `auto_ideas.enabled` | `true` | koi files tickets about what it finds ([routines](routines.md#autogenerated-ideas)) |
| `architecture_review.enabled` | `true` | weekly review of the whole code (uses tokens) |
| `jobs.disabled` | `[]` | idle jobs that never run ([routines](routines.md)) |
| `runs.keep_days` | `90` | days a run folder is kept; 0: forever |
| `project.enabled` | `true` | false: koi starts nothing for this project |
| `project.repo` | (required) | the git repository (required) |
| **This computer (`koi.yaml`)** | | |
| `max_agents_total` | `null` | agents at once across all projects; null: no cap |
| `projects_root` | `~/Code/koi-projects` | where `koi create project` makes repositories |
| `new_project_tool` | `""` | agent tool of new projects; empty: the one found |
| `dashboard` | `true` | start the dashboard with `koi up` |
| `dashboard_port` | `7777` | port of the dashboard |
| `dashboard_lan` | `false` | also serve it on your private network (phone) |
| `dashboard_lan_bind` | `""` | private IP to serve on; empty: detect |
| `dashboard_lan_hostname` | `""` | extra name for it, e.g. `mypc.local` |
| `backup_secrets` | `false` | put the `.env` files into the backups (no restart needed) |
| `kai.model` | `opus` | Claude model of kAI, the assistant |
| **Secrets (`.env` files)** | | |
| `CLAUDE_CODE_OAUTH_TOKEN` | — | subscription token from `claude setup-token` |
| `ANTHROPIC_API_KEY` | — | Claude in `api` mode |
| `OPENAI_API_KEY` | — | codex runs |
| `COPILOT_GITHUB_TOKEN` | — | copilot runs |
| `GEMINI_API_KEY` | — | gemini runs |
| `KOI_LOCAL_API_KEY` | — | key of the local AI server, if it needs one |
| `GITHUB_TOKEN` | — | pull requests and test results (project file only) |
<!-- settings:end -->

## Changing settings

```sh
koi get config -a                                   # every setting: value, default, origin (or --group git)
koi describe config billing.max_parallel            # what it does, allowed values, where the value comes from
koi set config billing.max_parallel 3               # this project (-p NAME, or run inside its repo)
koi set config billing.max_parallel 4 --global      # default for every project
koi set config billing.max_parallel --default       # drop the project value
koi set config GEMINI_API_KEY                       # secrets: asked hidden, or --stdin
koi edit config [project|global|secrets|project-secrets]
koi get config billing.max_parallel --show-origin   # 3<TAB>project
koi get config [KEY] --path                         # where the files are
```

- `koi set config` without arguments opens a menu in a terminal. Every change is validated, comments stay, and the old file is copied to `state/config-backups/` (newest 20 per file).
- The first hit wins: project file, then `defaults:`, then the built-in default. Secrets: environment, then the project's `.env`, then the shared one. Secret values are never printed.
- `billing.reserve_for_me` and `billing.pace` are for the whole computer only, because your Claude usage is one pool for all projects. `koi set config billing.pace burst` writes them to `defaults:`, also inside a repository folder; with `-p NAME` it is refused. A value an earlier version left in a project file does nothing (that project now gets the machine-wide value, or the built-in default); `koi doctor` names the file and key. `billing.max_parallel`, `billing.mode` and the USD caps stay per project; the projects on your subscription together run at most as many agents as the largest of their `max_parallel`.
- A running koi applies project settings without a restart. A run or command already going keeps what it started with; the next one uses the new values (`runner.cpus`, `runner.memory`, `runner.image` and the rest). A new `billing.mode` changes the budget at once and ends a wait the old one caused (`koi pause` stays). A new `git.work_branch` is created before the next run.
- `project.enabled: false`: no new run starts. Running agents finish and their work is kept, then koi leaves the project out; tickets stay where they are. `true` brings it back.
- Settings of `koi.yaml` (except `backup_secrets`, `billing.reserve_for_me` and `billing.pace`), secrets, `project.repo` and `runner.kind` need `koi down`, then `koi up`.
- `project.repo`, `project.enabled`, `runner.kind`, `commands.deploy` and `data.remote` cannot be set under `defaults:`. koi runs the last two on your computer with your keys, so only you write them.
- A key that a section does not know is an error that names it. A file shape koi cannot edit safely is refused; use `koi edit config`.

## CPU and memory of agents

`runner.cpus` limits CPU time, but `nproc` and `os.cpu_count()` inside a container still show every core of the computer. koi therefore tells agent runs and test containers the limit: `PYTEST_XDIST_AUTO_NUM_WORKERS` (so `pytest -n auto` starts that many workers), `OMP_NUM_THREADS` (`nproc` follows it), `PYTHON_CPU_COUNT`, `GOMAXPROCS`, `CARGO_BUILD_JOBS`, `RAYON_NUM_THREADS` and `CMAKE_BUILD_PARALLEL_LEVEL`. A value your project sets itself wins (`ENV` in its image, or in the command). The agent's prompt names the CPU and memory limit. The `local` runner has no limit.

## The six places

`koi get config` lists settings under six places (`--place P` shows one): `commands`, `gates` ([approval gates](workflow.md#approval-gates)), `rules` ([house rules](roles.md#house-rules)), `data` (what agents get of your data and secrets), `knowledge` (what they read first) and `tools` (MCP servers, skills). The rest is `koi`, how koi runs.

## Settings koi no longer has

Old files keep working. koi ignores a removed key, and the next `koi` command takes it out of `koi.yaml` and the project files once, after a copy to `state/config-backups/`. Your comments and other lines stay; `.env` files are never opened. It names each change on stderr and in `koi logs --events` (kind `settings_removed`), e.g. `limits.max_merging was 4, now always 2`. Nothing becomes writable for agents by this: old `rw` data without the removed `runner.mounts_rw: true` becomes `ro` ([data](data.md#modes)). A file koi cannot edit stays, and koi names the keys to delete. `koi down`, `koi doctor`, `koi smoke` and `koi run ci-check` never change files.
