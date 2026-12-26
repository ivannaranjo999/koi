# koi 🐟

[![tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

> A self-hosted software team of AI coding agents (Claude Code, Codex, …), run by an AI project manager.

You bring the ideas; koi's team makes them real. A builder takes each idea to a checked branch in a container, a small review reads the diff, and koi merges it by itself and updates the docs. With `workflow: standard`, a planner, programmer, reviewer and tester each take a step instead. It works on several projects at once, shows everything in a local dashboard, picks the lightest model of your agent tool that can do each job, and pauses and resumes around your usage limits or API budget.

```
idea ──► builder ──► diff review ──► merge (checks run) ──► main
            ▲             │
            └─ changes ───┘
```

**Status:** early, and building itself. It works end to end on one machine. See [DESIGN.md](DESIGN.md) for the plan.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/ivannaranjo999/koi/main/install.sh | sh
```

Needs `python3` 3.11+ and `git`; Docker is optional but recommended (the agents run in it). `install.sh` installs the latest release (the highest `vX.Y.Z` tag; `main` if there are none) with `uv tool`, else `pipx`, else a private venv, asks which AI tool you use (`claude`, `codex`, `copilot`, `gemini` or `local-ai`; Enter takes the one found on your machine) and shows its login step, builds the agent image with it if Docker works, and runs `koi doctor`. No sudo. Run it again to upgrade; it is safe to repeat. Overrides: `KOI_HOME` (default `~/.koi`), `KOI_REPO`, `KOI_VERSION` (e.g. `0.3.0`), `KOI_INSTALLER` (`uv`, `pipx` or `venv`), `KOI_TOOLS` (e.g. `codex` or `codex,claude`: no question, the first is for new projects, all go into the agent image). `curl ... | sh -s -- --tool codex` does the same as `KOI_TOOLS` and wins over it.

**What goes where:** the program lives in the tool environment (uv/pipx, or `~/.koi/venv` with `~/.local/bin/koi` linking to it); your data (projects, tickets, run history, `.env` tokens) lives in `~/.koi` (see [Where koi keeps things](docs/storage.md)); `~/.koi/state/install.json` records how koi was installed. The repository is not needed afterwards: delete the clone if you used one. If `~/.local/bin` is not on your `PATH`, the script says so and prints the line to add. See [Update](docs/getting-started.md#update) and [Uninstall](docs/getting-started.md#uninstall).

**Developers:** in a clone, use `python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'` instead; there is no `install.json`, so `koi update` leaves updating to you.

## Quick start

First give koi the AI you use; you need only one of them:

| Your AI | Set it up once |
|---|---|
| **Claude** (subscription) | run `claude setup-token`, then paste the token after `CLAUDE_CODE_OAUTH_TOKEN=` in `~/.koi/config/secrets.env` |
| **Codex** | run `codex login`, or add `OPENAI_API_KEY=...` to `~/.koi/config/secrets.env` |
| **GitHub Copilot** | add `COPILOT_GITHUB_TOKEN=...` to `~/.koi/config/secrets.env`: a fine-grained GitHub token with the permission "Copilot Requests" ([details](docs/executors.md#copilot-specifics)) |
| **Gemini** | add `GEMINI_API_KEY=...` to `~/.koi/config/secrets.env`, or run `gemini` once and choose Login with Google ([details](docs/executors.md#gemini-specifics)) |
| **Your own model** | `ollama pull qwen2.5-coder:14b`, then `koi config set local.model qwen2.5-coder:14b --global` ([local AI](docs/local-ai.md)) |

Then, whichever you chose:

```sh
koi system tool                   # shows your choice and its login step; `koi system tool codex` changes it
koi project new habit-tracker --idea "A web app to track daily habits with streaks"
#   or, in your own repo (an empty one works too):  cd ~/Code/your-project && koi init
koi up -d                         # starts every project + the dashboard
open http://localhost:7777
```

(`koi system image build` builds the agent image again if the installer skipped it because Docker was not running. More on the image, `koi init`, hand-edited tickets and the runners: [Getting started](docs/getting-started.md).)

`koi init` asks which AI tool to use, registers the repo with what koi detects and opens a chat with [kAI](docs/kai.md), which sets up the rest with you (`--yes`: detection only, no AI). kAI itself runs only on Claude: without a Claude login, `koi init` asks a few short questions instead, and the team works without it.

From then on, the only thing koi needs from you is ideas: in the dashboard, with `koi idea "…"`, or on Telegram. Questions about koi itself? `koi chat` opens [kAI](docs/kai.md), its assistant, in your terminal.

## How it works

- **The pipeline koi ships is `default`** (one builder session and a cheap diff review); `workflow: standard` keeps planner, programmer, reviewer and tester ([presets](docs/workflow.md#workflow-presets-default-design-standard-solo-strict-docs-only)).
- **The planner is the product owner.** Agents' questions and stuck tickets go back to it; you are asked only when a wrong guess is costly or permanent, and only that ticket waits; for other questions work goes on with a default you can still change ([planner questions](docs/workflow.md#planner-questions-and-assumptions)).
- **Planning is just in time**, models are picked per ticket, and runs are paced around your usage limits or API budget ([workflow](docs/workflow.md)).
- **koi merges by itself** once review, tests and the full check pass: conflicts are escalated cheaply (git, rules, a small resolver agent, the programmer) and releases are tagged for you ([merging](docs/merging.md)).
- **Once a week one strong-model run reviews the whole code** for things built twice and growing files, and files at most one cleanup ticket. It uses tokens; `koi config set architecture_review.enabled false` turns it off ([architecture review](docs/routines.md#weekly-architecture-review)).
- **No AI in the coordinator.** Plain code does the scheduling, git work and budgets.

## Documentation

- [Getting started and upkeep](docs/getting-started.md): the agent image, `koi init`, update, uninstall
- [Workflow](docs/workflow.md): planning, scheduling, models, pacing, idle jobs
- [Merging, conflicts and releases](docs/merging.md): merge queue, resolver, full check, hotfix lane, CI parity
- [Roles, brain, skills](docs/roles.md): override and custom roles, house rules, project brain, skills, commit credit
- [Dashboard and phone access](docs/dashboard.md)
- [At a glance](docs/glance.md): the approved short, visual look for the terminal, dashboard and Telegram
- [At a glance: more](docs/glance-more.md): the same look for doctor, jobs, dashboard and Telegram
- [Real data for agents](docs/data.md): `runner.mounts`, per-run copies, refused secret paths
- [Knowledge sources](docs/knowledge.md): `knowledge.sources`, notes from outside the repo (an Obsidian vault) that agents read first
- [Deploys](docs/deploy.md): deploy after a merge or a release, health checks, failures, and who may set the commands
- [Local AI](docs/local-ai.md): run agents on your own hardware with Ollama or another OpenAI-compatible server
- [Commands and Telegram](docs/cli.md)
- [kAI](docs/kai.md): `koi chat`, the assistant for using koi: what it can see and do, its container and model
- [Configuration and settings](docs/settings.md): the generated settings table, MCP servers, `koi config`
- [Issue mirror and where koi keeps things](docs/storage.md)
- [Queue reasons](docs/queue.md), [Docker gate](docs/docker-gate.md), [Executors](docs/executors.md), [Testing](docs/testing.md), [Routines](docs/routines.md), [Architecture](docs/architecture.md)

## Billing, honestly

- **Solo developers:** sign in with **your own** Claude subscription. koi runs the official, unmodified `claude` CLI and reads your limits with `claude -p "/usage"`, which costs nothing. With `billing.pace: even` (default) it spreads the 5-hour session window and the 7-day week: the session may run 10% ahead of the elapsed share of its window and runs 1 agent up to 30% ahead, further ahead it waits (no reset time in `/usage`: 1 agent, but no session limit up to 10% used, as in a new window that has not started yet); the week is tighter ("pocket money for 7 days", `pace_week_full` 5 and `pace_week_slow` 10 points by default: full speed up to +5, 1 agent up to +10, wait beyond, so the first day cannot burn what later days need); the reason names the window, e.g. `week 70% used but 55% of the week has passed, 15 ahead (limit +10)`, and a resume time. After such a pause koi goes on only when the window is `pace_resume_margin` points (default 2) under the limit where it paused (week +8, session +28), so it works longer at a time instead of pausing again after a minute; the pause names that point (`goes on at +8`). `koi usage` and `koi status` show `week: 38% used, 14% passed, 24 ahead (limit +10)`. An old `pace_margin_week` still loads (full = margin, slow = margin + 5 points). A window that is on pace is not slowed by the fixed slow-down line (`slow_band` below the stop line, 50% by default); `pace: session` or `week` paces only that window; `pace: burst` uses the window as fast as possible, and when the session % is known but its reset time is not, it runs 1 agent (never burst) and logs one warning. It slows down as you get near your limits, stops at `reserve_for_me` (30% kept for you by default), and resumes on its own at the reset time. A window whose `/usage` line has no reset time is shown as "reset time unknown" in the dashboard, by `koi usage` and in `koi status` (a `usage:` line, shown only then). Anthropic's usage limits assume ordinary individual use, so keep `max_parallel` modest.
- **Companies, or offering koi to others:** use an Anthropic API key, with caps per ticket, per day and per month.
- koi never collects, shares or routes anyone else's Claude login. See §7 of the design.

## Safety

Agents work in isolated checkouts and never push. The coordinator saves their work to a `koi/T-…` branch. Only after review and tests pass does it push that branch and open a PR (or send you a compare link). **You merge.** Agents get only their AI tool's credential, never your GitHub token.

## License

Apache-2.0
