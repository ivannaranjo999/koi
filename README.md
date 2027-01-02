# koi 🐟

[![tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

> A self-hosted software team of AI coding agents (Claude Code, Codex, …), run by an AI project manager.

You bring the ideas; koi's team makes them real. A builder takes each idea to a checked branch in a container, docs included, a small review reads the diff, and koi merges it. In a repository of your own, you merge unless you let koi do it. You can also write your own steps, with your own agent prompts. It works on several projects at once, shows everything in a local dashboard, picks a model of your AI tool for each job, and pauses and resumes around your usage limits or API budget.

```
idea ──► builder ──► diff review ──► merge (checks run) ──► main
            ▲             │
            └─ changes ───┘
```

**Status:** early, and building itself. It works end to end on one machine. Why it is built this way: [DESIGN.md](DESIGN.md).

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/ivannaranjo999/koi/main/install.sh | sh
```

Needs `python3` 3.11+ and `git`. Docker is optional but recommended: the agents run in it. No sudo.

The script installs the latest release, asks which AI tool you use (`claude`, `codex`, `copilot`, `gemini` or `local-ai`), builds the agent image if Docker works and runs `koi doctor`. Run it again to upgrade.

| Override | Means |
|---|---|
| `KOI_HOME` | where your data goes (default `~/.koi`) |
| `KOI_VERSION` | a release, e.g. `0.3.0` |
| `KOI_INSTALLER` | `uv`, `pipx` or `venv` |
| `KOI_TOOLS`, or `--tool` after `sh -s --` | the AI tool, e.g. `codex,claude`: no question |
| `KOI_REPO` | another source repository |

Your projects, tickets, history and tokens live in [`~/.koi`](docs/storage.md). If `~/.local/bin` is not on your `PATH`, the script prints the line to add. See [update](docs/getting-started-upkeep.md#update) and [uninstall](docs/getting-started-upkeep.md#uninstall).

**Developers:** in a clone, use `python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'`; `koi update` then leaves updating to you.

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
# the dashboard: http://localhost:7777
```

`koi init` asks which AI tool to use, registers the repo and opens a chat with [kAI](docs/kai.md), which sets up the rest with you. kAI runs only on Claude: without a Claude login, `koi init` asks a few short questions instead, and the team works without it. More: [getting started](docs/getting-started.md).

After that, all koi needs from you is ideas: in the dashboard or with `koi idea "…"`. Questions about koi? `koi chat`.

## How it works

- **The `default` workflow** is one builder session and a small diff review; `design` adds your OK on design work, or write [your own stages and roles](docs/workflow.md#your-own-stages-and-roles).
- **The builder is the product owner.** You are asked only when a wrong guess is costly or permanent ([when an agent asks you](docs/workflow.md#when-an-agent-asks-you)).
- **Merging and releases** are koi's job, if you let it ([merging](docs/merging.md)).
- **Once a week** a strong model reviews the whole code and files at most one cleanup ticket. It uses tokens; off: `koi set config architecture_review.enabled false` ([more](docs/routines.md#weekly-architecture-review)). Existing projects start with it off.
- **No AI in the coordinator.** Plain code does scheduling, git and budgets.

## Documentation

All pages, in four groups: **[docs/index.md](docs/index.md)**. Often needed:

- [Getting started](docs/getting-started.md), [tickets](docs/tickets.md), [workflow](docs/workflow.md)
- [Dashboard and phone access](docs/dashboard.md)
- [Commands](docs/cli.md), [settings](docs/settings.md)

## Billing, honestly

| You | Sign in with | koi's limits |
|---|---|---|
| Solo developer | **your own** subscription | paces your usage windows and keeps 30% for you (`billing.reserve_for_me`) |
| Company, or offering koi to others | an API key | caps per ticket, day and month |

koi runs the official, unmodified CLI of your AI tool. With Claude it reads your limits with `claude -p "/usage"`, which costs nothing ([pacing](docs/workflow.md#pacing-the-usage-windows)). Usage limits assume ordinary individual use, so keep `max_parallel` modest. koi never collects, shares or routes anyone else's login.

## Safety

Agents work in separate checkouts and never push; the coordinator saves their work to a `koi/T-…` branch. With `git.auto_merge` on, koi merges after the review and the tests of the merged code pass. With it off, **you merge**: koi opens a pull request, sends a link or leaves the branch. Runs never get your GitHub token. More: [trust and safety](DESIGN.md#trust-and-safety).

## Contributing

To contribute, read [CONTRIBUTING](CONTRIBUTING.md) first: it has the contributor agreement.

## License

koi is licensed under [AGPL-3.0-only](LICENSE); third-party parts it bundles keep their own licences ([NOTICE](NOTICE)).

- Use it freely, also at work.
- If you distribute koi, or let others use a changed koi over a network, give them its source under the same licence. The dashboard's "Source and licence" link and `koi -h` point to the source: in a changed koi, set `SOURCE_REPO` in `src/koi/licence.py` to yours.
- Using koi puts no licence on the projects it works on: their code belongs to their owners. The few pieces of koi's own that can end up in a project (such as the starter README and CHANGELOG) may be used under any terms; see the additional permission in [NOTICE](NOTICE).
- Versions up to and including 0.14.28 stay Apache-2.0.
