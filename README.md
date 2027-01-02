# koi 🐟

[![tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

> A self-hosted software team of AI coding agents (Claude Code, Codex, …), run by an AI project manager.

You bring the ideas; koi's team makes them real. A builder takes each idea to a checked branch in a container, a small review reads the diff, and koi merges it by itself and updates the docs. You can also write your own steps, with your own agent prompts. It works on several projects at once, shows everything in a local dashboard, picks the lightest model of your agent tool that can do each job, and pauses and resumes around your usage limits or API budget.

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
| **Your own model** | `ollama pull qwen2.5-coder:14b`, then `koi set config local.model qwen2.5-coder:14b --global` ([local AI](docs/local-ai.md)) |

Then, whichever you chose:

```sh
koi get tool                      # shows your choice and its login step; `koi set tool codex` changes it
koi create project habit-tracker --idea "A web app to track daily habits with streaks"
#   or, in your own repo (an empty one works too):  cd ~/Code/your-project && koi init
koi up -d                         # starts every project + the dashboard
open http://localhost:7777
```

(`koi run image` builds the agent image again if the installer skipped it because Docker was not running. More on the image, `koi init`, hand-edited tickets and the runners: [Getting started](docs/getting-started.md).)

`koi init` asks which AI tool to use, registers the repo with what koi detects and opens a chat with [kAI](docs/kai.md), which sets up the rest with you, and proposes any tools the project needs that the agents' image lacks (`--yes`: detection only, no AI). kAI itself runs only on Claude: without a Claude login, `koi init` asks a few short questions instead, and the team works without it.

From then on, the only thing koi needs from you is ideas: in the dashboard or with `koi idea "…"`. Questions about koi itself? `koi chat` opens [kAI](docs/kai.md), its assistant, in your terminal.

## How it works

- **The pipeline koi ships is `default`** (one builder session and a cheap diff review); `design` adds your OK on design work, or write [your own stages and roles](docs/workflow.md#your-own-stages-and-roles).
- **The builder is the product owner.** Agents' questions and stuck tickets go back to it; you are asked only when a wrong guess is costly or permanent, and only that ticket waits ([when an agent asks you](docs/workflow.md#when-an-agent-asks-you)).
- **Planning is just in time**, models are picked per ticket, and runs are paced around your usage limits or API budget ([workflow](docs/workflow.md)).
- **koi merges by itself** once the review and the tests of the merged code pass: conflicts are escalated cheaply (git, rules, a small resolver agent, the builder) and releases are tagged for you ([merging](docs/merging.md)).
- **Once a week one strong-model run reviews the whole code** for things built twice and growing files, and files at most one cleanup ticket. It uses tokens; `koi set config architecture_review.enabled false` turns it off ([architecture review](docs/routines.md#weekly-architecture-review)).
- **No AI in the coordinator.** Plain code does the scheduling, git work and budgets.

## Documentation

- [Getting started and upkeep](docs/getting-started.md): the agent image, `koi init`, update, uninstall
- [Workflow](docs/workflow.md): planning, scheduling, models, pacing, idle jobs
- [Tickets](docs/tickets.md): look at one, change, close or drop it, and what waits for you
- [Merging, conflicts and releases](docs/merging.md): merge queue, resolver, hotfix lane, CI parity
- [Roles, brain, skills](docs/roles.md): override and custom roles, house rules, project brain, skills, commit credit
- [Dashboard and phone access](docs/dashboard.md)
- [At a glance](docs/glance.md): the approved short, visual look for the terminal and dashboard
- [At a glance: more](docs/glance-more.md): the same look for doctor, jobs and dashboard
- [Real data for agents](docs/data.md): `runner.mounts`, per-run copies, refused secret paths
- [Knowledge sources](docs/knowledge.md): `knowledge.sources`, notes from outside the repo (an Obsidian vault) that agents read first
- [Deploys](docs/deploy.md): deploy after a merge or a release, health checks, failures, and who may set the commands
- [Local AI](docs/local-ai.md): run agents on your own hardware with Ollama or another OpenAI-compatible server
- [Commands](docs/cli.md): one pattern, `koi VERB THING [NAME]`, and the few commands beside it
- [kAI](docs/kai.md): `koi chat`, the assistant for using koi: what it can see and do, its container and model
- [Configuration and settings](docs/settings.md): every setting in one table, `koi set config`
- [MCP servers](docs/mcp.md) and [project tools](docs/project-tools.md): what else agents may use
- [Where koi keeps things](docs/storage.md)
- [Queue reasons](docs/queue.md), [Docker gate](docs/docker-gate.md), [Executors](docs/executors.md), [Testing](docs/testing.md), [Routines](docs/routines.md), [Architecture](docs/architecture.md)

## Billing, honestly

- **Solo developers:** sign in with **your own** Claude subscription. koi runs the official, unmodified `claude` CLI and reads your limits with `claude -p "/usage"`, which costs nothing. With `billing.pace: even` (default; like `reserve_for_me` set once for all your projects) it spreads the 5-hour session window and the 7-day week so that they reach your stop line (`reserve_for_me`) at the reset, not before: the even pace is the share of the window passed × the line, e.g. 35% in the middle of the week with 30% kept for you. The session may run 10 points ahead of it at full speed and with 1 agent up to 30, further ahead it waits (no reset time in `/usage`: 1 agent, but no session limit up to 10% used, as in a new window that has not started yet); the week is tighter (5 and 10 points). This allowance is never more than half of the points left between the even pace and the line, so it shrinks to nothing at the reset. The reason names the window, e.g. `week 50% used, even pace 35% (50% of the week passed), 15 ahead (limit +10)`, and a resume time. After such a pause koi goes on only when the window is 2 points under the limit, so it works longer at a time instead of pausing again after a minute ([details](docs/workflow.md#pacing-the-usage-windows)). A window that is on pace is not slowed by the fixed slow-down line (20 points below the stop line, 50% by default); `pace: session` or `week` paces only that window; `pace: burst` uses the window as fast as possible, and when the session % is known but its reset time is not, it runs 1 agent (never burst) and logs one warning. It slows down as you get near your limits, stops at `reserve_for_me` (30% kept for you by default), and resumes on its own at the reset time. A window whose `/usage` line has no reset time is shown as "reset time unknown" in the dashboard, by `koi get usage` and in `koi status` (a `usage:` line, shown only then). Anthropic's usage limits assume ordinary individual use, so keep `max_parallel` modest.
- **Companies, or offering koi to others:** use an Anthropic API key, with caps per ticket, per day and per month.
- koi never collects, shares or routes anyone else's Claude login. See §7 of the design.

## Safety

Agents work in isolated checkouts and never push. The coordinator saves their work to a `koi/T-…` branch. With `git.auto_merge` on, koi merges after the review and the tests of the merged code pass. With it off, koi pushes the branch after the review and opens a PR (or sends you a compare link), and **you merge**. Agents get only their AI tool's credential, never your GitHub token.

## Contributing

To contribute, read [CONTRIBUTING](CONTRIBUTING.md) first: it has the contributor agreement.

## License

koi is licensed under [AGPL-3.0-only](LICENSE); third-party parts it bundles keep their own licences ([NOTICE](NOTICE)).

- Use it freely, also at work.
- If you distribute koi, or let others use a changed koi over a network, give them its source under the same licence. The dashboard's "Source and licence" link and `koi -h` point to the source: in a changed koi, set `SOURCE_REPO` in `src/koi/licence.py` to yours.
- Using koi puts no licence on the projects it works on: their code belongs to their owners. The few pieces of koi's own that can end up in a project (such as the starter README and CHANGELOG) may be used under any terms; see the additional permission in [NOTICE](NOTICE).
- Versions up to and including 0.14.28 stay Apache-2.0.
