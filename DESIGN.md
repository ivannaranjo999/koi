# koi: design

Why koi is built the way it is. How to use it: [README](README.md) and [the docs](docs/index.md). How the code is laid out: [architecture](docs/architecture.md). The first plan is in git history.

> **Why "koi":** koi live together in a pond. In the legend, a koi that climbs the waterfall becomes a dragon: a tool that improves itself.

## Why koi exists

You bring ideas; a team of AI coding agents turns them into checked, merged changes. It runs on your own machine, on your own subscription or API key, also while you are away.

| Who | Pays with | Cares about |
|---|---|---|
| Solo developer | a subscription | easy setup, work goes on after a limit resets, capacity left for themselves |
| Team or company | an API key | spending caps, cost reports, a record of what happened |

Goals: easy to start, cheap in tokens, safe by default, and always visible: what runs, what it costs, what waits for you.

Not goals: replacing your judgement on product direction, security or money; hosting koi as a service for others.

## Principles

1. **Plain code first, AI only for judgement.** Scheduling, state, retries, limits and budgets are Python. The coordinator spends no tokens on them.
2. **One writer per piece of state.** Only the coordinator changes a ticket's status during work. Agents report results.
3. **Short sessions, written handoffs.** Every run starts fresh from the ticket, a short handoff and the project brain (short notes about the project), never from an old conversation.
4. **Everything can pause and resume.** A usage limit, a budget cap, a restart or you may stop a run; koi keeps its work.
5. **Files where people read.** Tickets and brain notes are markdown, kept outside your repository, so branches never conflict over them. Machine data is in SQLite.
6. **Text from tickets is data, not orders.** It describes work and cannot widen what an agent may do.
7. **Few parts.** One runtime dependency (PyYAML). No file watcher, no server database, no agent framework: the AI tool's own CLI is the agent.

## How the work flows

```
idea ─► builder ─► review ─► merge, with the project's tests ─► done
           ▲          │
           └─ changes ┘
```

- The builder owns a ticket: it plans, builds, runs and checks it, and splits an idea only when it is too big for one.
- The reviewer reads the diff and changes no code.
- The builder is the product owner: questions go back to it. You are asked when a wrong guess is costly or permanent.
- You can write your own stages and roles, and add steps that wait for your OK ([workflow](docs/workflow.md)).

## Trust and safety

| Risk | Protection |
|---|---|
| A bad change lands | Agents work on a `koi/*` branch in their own checkout. Before koi merges: the workflow's review and the tests of the merged code, when the project has a test command |
| You want the last word | `git.auto_merge: false`: you merge. koi sets this for existing projects |
| An agent pushes or deploys | Agents never push. The coordinator does all git work on the host; runs never get your `GITHUB_TOKEN` |
| Secrets leak | Runs get their AI tool's login, plus what you give the project. Secrets live in `.env` files, never in settings files or logs |
| An agent reaches your files | With Docker a run sees its own folders and the [data you allow](docs/data.md). The local runner does not isolate |
| Prompt injection from ticket or web text | Role prompts treat it as data; the AI tool limits each role's tools. A run still has network access |
| Runaway cost or loops | Turn and time limits, caps on attempts and review rounds, [usage pacing](docs/workflow.md#pacing-the-usage-windows) or API budgets |
| Others reach the dashboard | It listens on `127.0.0.1` only, unless you [open it to your phone](docs/dashboard.md) |

koi only runs the official, unmodified CLI of your AI tool, with your own login. It never collects or passes on anyone else's. Anyone who offers koi to others uses API keys.
