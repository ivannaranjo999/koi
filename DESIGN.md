# koi — Design

> Status: v0 implemented · 2026-12-08 (see §17 and §18 for where the code differs from this plan) · roles brought up to date 2026-12-27
> An open-source, self-hosted software team made of AI coding agents (Claude Code, Codex, …), run by a coordinator that acts as the team's project manager.
>
> **Why "koi":** koi live together in a pond. In the legend, a koi that climbs the waterfall becomes a dragon — a tool that improves itself. The command is `koi`, like `git`.

---

## 1. Vision

You write a goal ("add dark mode", "fix the login bug"). koi turns it into tickets, assigns them to agents (builder, UI/UX, reviewer), runs them in containers, and reports progress on Telegram. A human approves what matters, such as merges, deploys and anything risky. Everything else runs on its own, including overnight and while you're away.

The first project koi works on is **koi itself**.

### Who it is for

| User | Pays with | What they care about |
|---|---|---|
| Solo developer | Claude subscription (Pro / Max) | Easy setup, work continues after usage limits reset, keeping some capacity for themselves |
| Company / team | Anthropic API key (pay per token) | Spending caps, cost reports, scaling, audit trail |

### Goals

1. **Easy to use**: try it in 5 minutes with Docker. One config file, one command to start and one to stop.
2. **Smart inside**: a real coordinator that plans, assigns, catches loops and escalates.
3. **Token-efficient**: cost per ticket close to what a careful human using the same AI tool by hand would spend.
4. **Safe by default**: limited permissions, and a human approves merges and risky actions.
5. **Visible**: you always know what each agent is doing, what it costs and what is waiting for you.
6. **Two billing modes**: API budgets and subscription pause/resume are both built in from the start.
7. **Scales when needed**: Docker by default, Kubernetes when you want more parallel agents.

### Not goals (for now)

- Replacing human judgement on product direction, security or money.
- Supporting model providers other than Claude (a v0 limit: other tools came later, see `docs/executors.md`).
- Multi-tenant SaaS hosting. koi is self-hosted.

---

## 2. Design principles

1. **Plain code first, AI only for judgement.** Scheduling, state changes, retries, limits and budget are ordinary Python. The AI is used only where a judgement is needed.
2. **One writer per piece of state.** Only the coordinator changes ticket status. Agents report results; they never edit the board.
3. **Short sessions, written handoffs.** Every agent run is a fresh session that starts from a ticket and a short handoff note, never from a long conversation history.
4. **Everything can be paused and resumed.** Any run can be stopped at any time (out of tokens, out of budget, human pressed pause) and continued later without losing work.
5. **Files over databases where humans read them.** Tickets are markdown, readable in Obsidian or any editor. Only machine data (runs, costs) goes in SQLite.
6. **Text from tickets and chat is data, not orders.** Agents follow their role instructions. Ticket text describes work but cannot widen an agent's permissions.

---

## 3. Architecture

```
            ┌─────────────────────┐        ┌──────────────┐
  Human ───►│  Telegram bot       │◄──────►│              │
  (phone)   └─────────────────────┘        │              │
                                           │ COORDINATOR  │
  Human ───► Board (markdown tickets) ◄───►│  (Python)    │──► SQLite (runs, costs, events)
  (Obsidian)                               │              │
                                           │  Engine      │
                                           │  Brain       │
                                           │  Budget      │
                                           └──────┬───────┘
                                                  │ start / watch / stop
                                         ┌────────┴────────┐
                                    DockerRunner       K8sRunner
                                         │                 │
                                ┌────────┴─────────────────┴───────┐
                                │  Agent containers (1 per run)    │
                                │  Claude Code headless + role     │
                                │  works on a git branch           │
                                └────────────────┬─────────────────┘
                                                 │ push branch / open PR
                                                 ▼
                                              GitHub ──► Human merges
```

### Components

| Component | Job | AI? |
|---|---|---|
| **Board** | Folder of markdown tickets: the source of truth for the work | — |
| **Coordinator Engine** | State machine, scheduling, limits, retries, loop detection | No |
| **Coordinator Brain** | Judgement calls: triage failures, pick role/model, write summaries | Yes, rarely |
| **Budget Manager** | Tracks spend and usage limits; decides how many agents may run | No |
| **Runner** | Starts, watches, stops agent containers (Docker or Kubernetes) | No |
| **Agent container** | Runs one role on one ticket, then exits | Yes |
| **Notifier** | Telegram messages and commands | No (summaries come from the Brain) |
| **Store** | SQLite: runs, costs, events, pause state | — |
| **Dashboard** (v2) | Local web page: live agents, logs, costs, resources, on/off | — |

---

## 4. The board: markdown tickets

### Location

The board lives **outside the code repository**, by default in `~/.koi/projects/<project>/board/`. You can point it at a folder in an Obsidian vault. The reason: agents work on many git branches at once, and keeping tickets out of the code repo means branches never conflict over ticket files. The board folder can be its own git repo for history.

```
board/
  T-001-runner-interface.md
  T-002-docker-runner.md
  goals/
    G-001-bootstrap-koi.md
  handoffs/
    T-002/
      01-builder.md
      02-reviewer.md
```

### Ticket format

```markdown
---
id: T-002
title: Docker runner
status: in_progress        # see state machine
role: programmer           # who writes the code: uiux, or programmer = the builder
priority: 2                # 1 = highest
depends_on: [T-001]
ships_with: [T-003]        # merge only together with these (optional, symmetric)
goal: G-001
model: auto                # auto | haiku | sonnet | opus
budget_usd: 3.00           # API mode cap for this ticket (optional)
attempts: 1
branch: koi/T-002-docker-runner
pr: null
created: 2026-12-08
updated: 2026-12-08
---

## Goal
Implement DockerRunner that satisfies the Runner interface from T-001.

## Acceptance criteria
- [ ] `start(run)` launches a container with the right image, env and volume
- [ ] `status(run)` reports running / finished / failed
- [ ] `stop(run)` stops the container gracefully (SIGTERM, then SIGKILL after 30 s)
- [ ] Unit tests pass

## Notes
(notes of a human or the builder)

## Log
- 2026-12-08 10:02 builder: started (run r-0042)
- 2026-12-08 10:40 builder: planned, built and checked → handoffs/T-002/01-builder.md
```

Humans may edit anything except the fields the coordinator owns (`status`, `attempts`, `branch`, `pr`, `updated`, `## Log`). To move a ticket by hand, use a Telegram command or set `status:` in the file. The coordinator checks every change.

### State machine

```
 Backlog ──► Planned ──► In progress ──► Review ──► Ready to merge ──► Done
    ▲           │              │            │              │
    │           └──────────────┴────────────┘              │
    │            (failed / changes requested → back)       │
    │                                                      │
    └──── Needs human ◄── (any stage: loop, risk, unclear, out of attempts)
          Paused      ◄── (any running stage: budget, usage limit, /pause)
```

| Status | Who acts | Leaves when |
|---|---|---|
| `backlog` | builder | It starts on the idea → `in_progress`, or splits it into tickets → `split` |
| `planned` | Coordinator schedules | Dependencies done and a slot is free → `in_progress` |
| `in_progress` | builder / uiux | Branch pushed and handoff written → `review`, or the next coding role of a build sequence (`build_roles` in the builder's result, e.g. builder then uiux; ticket meta `then_roles`) continues on the same branch |
| `review` | reviewer | Approved → `ready_to_merge`; changes requested → `in_progress` |
| `ready_to_merge` | Coordinator, or **Human** with `git.auto_merge` off | Checks of the merged code pass and it lands, or the human merges the PR → `done` |
| `needs_human` | **Human** | Human answers on Telegram or edits the ticket |
| `paused` | Coordinator | Budget or usage available again → previous status |
| `done` | — | — |

---

## 5. The coordinator

### Engine (plain Python, no tokens)

It runs as one long-lived process. It is **event-driven, never polling an AI**:

- **File watcher** on the board: tickets created or edited.
- **Runner events**: run finished, failed or timed out.
- **Timer** (every 30 s): check for timeouts, budget resets and scheduled resumes.
- **Telegram commands**.

Each event runs one step:

```
on event:
    update state from event
    for ticket in tickets that changed:
        apply transition rules
    schedule():
        slots = min(config.max_parallel,
                    budget.allowed_parallel(),
                    runner.capacity())
        candidates = tickets ready for an agent (deps done, not paused),
                     sorted by bug first, then priority, then later
                     workflow stage first, then number (see "Scheduling order")
        respect per-role limits (e.g. max 1 uiux at a time)
        start runs for the top candidates until slots are full
    notify about anything a human should see
```

### Decision records
Every decision the engine takes writes one row to the `decisions` table of `state.db` (`Store.decision`, read with `Store.decisions(ticket_id, limit)`): `ts`, `ticket_id` (may be empty), `kind`, `choice`, `reason` (plain words, at most 200 characters) and `data` (a small JSON object). Kinds: `start` (which ticket runs, or waits on `max_same_file`), `model` (choice and escalation), `split` (split or single ticket), `pacing` (usage gate and pauses), `merge`, `resolver`, `release`, `retry` (bounce, failed attempt, re-plan) and `needs_human`. Records never hold secrets or prompts, and writing one never changes ticket flow (a failed insert is ignored). Display is separate.

### Loop and failure detection (plain rules)

| Rule | Default | Then |
|---|---|---|
| Max attempts per stage | 2 | → `needs_human` |
| Max turns per run (`--max-turns`) | 40 | Run ends; Brain triages |
| Wall-clock timeout per run | 45 min | Stop container; Brain triages |
| Max cost per ticket (API mode) | `budget_usd` or 5 USD | → `needs_human` |
| Same failure twice (same test or error signature) | — | → `needs_human` without a third try |
| Review bounces back more than 2 times | — | → `needs_human` |

### Brain (AI, used rarely)

| When | Model | Output |
|---|---|---|
| A run failed or timed out | Haiku | `retry` / `replan` / `needs_human`, plus one sentence why |
| A ticket has `role: auto` or `model: auto` | Haiku | Role and model choice |
| Daily summary (or `/summary`) | Haiku | A short Telegram message |
| A new goal arrives | — | Not the Brain: it becomes a `backlog` ticket for the **builder**, which plans and builds it, or splits it into tickets only when the parts are independent or one ticket would exceed ~15 turns; each new ticket carries a `split_reason` that is stored in its front matter and in the `split` decision |

The Brain gets small, fixed prompts with only the facts it needs (ticket front matter, last handoff, error tail). It never reads the whole repo.

---

## 6. Agents

### Roles

| Role | Does | Allowed to | Default model |
|---|---|---|---|
| **builder** | Owns a ticket from idea to checked change: plans it (or splits a big idea), builds it with tests, runs the product, checks its own diff | Read/write repo, run tests, commit to the ticket branch | By ticket size (§18, Models) |
| **uiux** | Visual and interaction work, screenshots | Same as the builder, plus browser/screenshot tools | Sonnet |
| **reviewer** | Reviews the **diff only** against the plan and acceptance criteria | Read repo and diff, write review. **No code changes.** | Sonnet |
| **resolver** | Resolves a merge conflict koi's automatic rules could not (auto-merge only), in the conflicted merge checkout | Edit inside conflict regions, run the verify command, commit the merge. Context: only the hunks and both tickets' goals. Never pushes. | Haiku, one tier up on a second try |

Each role is one file, `roles/<role>.md` (system prompt plus allowed tools plus default model), kept **byte-for-byte stable** so prompt caching works.

### One run = one container

```
Input (mounted / env):
  ROLE, TICKET_ID, MODEL, MAX_TURNS
  /work/ticket.md              (read-only copy)
  /work/handoffs/*.md          (read-only, previous stages)
  /work/project-summary.md     (read-only, 1-page project memory)
  /work/repo                   (fresh clone, checked out on the ticket branch)
  Auth: ANTHROPIC_API_KEY  or  CLAUDE_CODE_OAUTH_TOKEN
        GITHUB_TOKEN (fine-grained, this repo only)

Runs:
  claude -p "<role task prompt>" \
    --append-system-prompt "$(cat roles/$ROLE.md)" \
    --model $MODEL --max-turns $MAX_TURNS \
    --allowedTools "<from role file>" \
    --output-format stream-json --verbose

Output:
  /out/handoff.md       (required: what I did, what's left, files that matter, open questions)
  /out/result.json      (status: success | failed | blocked | needs_human, summary, risk flags)
  /out/stream.jsonl     (full event log → dashboard "agent chat")
  git: commits pushed to the ticket branch (builder/uiux only)
Exit code: 0 = finished (see result.json), non-zero = crashed
```

The coordinator reads the `result` event from `stream.jsonl` for **cost, token usage and session id**, and stores them in SQLite.

### Handoff note (the key to token efficiency)

Maximum about 40 lines. Template:

```markdown
# T-002 · builder · run r-0042
## Done
## Not done / next step
## Files that matter
## Decisions and why
## Questions for human (if any)
```

The next agent reads the ticket, the handoffs and the project summary, **not** the previous agent's conversation.

### Project summary (shared memory)

`board/project-summary.md`: one page covering the stack, layout, how to run tests and conventions. The builder updates it when something important changes. Every agent reads it first instead of exploring the repo from scratch.

### Project brain (knowledge base)

Not the coordinator "Brain" of §5: this is a per-project folder of short markdown notes (`Brief`, `Map`, `Map - <Area>`, `Decisions`, `Log`, `Log YYYY-MM`), Obsidian-readable, at `brain.path` or `~/.koi/projects/<project>/brain/`. Plain code (`koi/brain.py`) handles it; no AI.

- **Why: tokens.** Agents spend much of a run rediscovering the layout. A few short notes (`Brief`, `Map`, and only the area maps the ticket's `brain_areas` names, capped at `brain.max_context_bytes`) are copied into `ctx/brain/` and read first. Notes are capped at `brain.max_note_lines` so they stay cheap: a longer note is never rejected, koi splits it into an index and sub-notes when staged, and archives old Log/Decisions entries after a merge.
- **Why apply after merge: parallel branches.** Several tickets run at once on separate branches. If notes changed the brain as soon as a run finished, other runs would read knowledge about code that may never merge, and a rejected or abandoned ticket would leave false notes behind. So a successful run's `out/brain/` is validated (name whitelist, line limit, `updated:` frontmatter, secret patterns) and staged in `brain-pending/<ticket>/`; the notes are applied (atomic write per note) only when the ticket is done after a merge, and `Log.md` gets one line per merged ticket, older months rolling into `Log YYYY-MM.md`. Failed tickets keep their pending notes for retries, and every later run of the ticket gets them in `ctx/brain-staged/` (the reviewer reviews them there, since they are not in the diff).
- **Brain-first flow.** The shared role prompt (stable text) holds the note rules and "brain first, then only the files the map points to"; every role says so, the reviewer also checks that map notes touched by the diff are updated. The builder writes `Decisions.md` and sets `brain_areas` per ticket, which drives which area maps are assembled. A missing `Brief.md` is flagged in the builder's user prompt (variable data stays out of the system prompt), and the planner then creates a cheap "Build the project brain" ticket first; the engine has no special bootstrap logic.
- **Never in the way.** Assembly, staging and applying are wrapped so a brain error is only an event; it never fails a run or blocks a merge.

---

## 7. Billing modes and the Budget Manager

Both modes share one interface:

```python
class Budget(Protocol):
    def allowed_parallel(self) -> int: ...          # how many runs may be active now
    def can_start(self, ticket) -> bool: ...
    def record(self, run_result) -> None: ...       # cost / usage from result event
    def on_limit_hit(self, run, info) -> Resume: ... # when to try again
```

### API mode (companies)

```yaml
billing:
  mode: api
  caps:
    per_ticket_usd: 5
    per_day_usd: 30
    per_month_usd: 400
  warn_at: 0.8          # Telegram warning at 80 % of any cap
```

- Cost comes from each run's result (`total_cost_usd`), stored per ticket, role, model and day.
- When a cap would be crossed, no new runs start. Running ones finish (each is already limited by max turns). Affected tickets go to `paused` with the reason "budget", and Telegram tells you.
- Day and month caps reset on schedule. Paused tickets resume on their own.

### Subscription mode (solo developers)

```yaml
billing:
  mode: subscription
  max_parallel: 2           # more agents only reach the limit sooner
  reserve_for_me: 0.3       # try to leave ~30 % of the window for your own use
  quiet_hours: null         # e.g. "09:00-18:00" = only run outside working hours
```

#### Reading the limits: `claude -p "/usage"`

`claude -p "/usage" --output-format json` runs a **local command**: it uses no tokens (`total_cost_usd: 0`, zero tokens in the result). Its `result` text gives the current limits and reset times. Tested 2026-12-08 on Claude Code 2.1.339:

```
You are currently using your subscription to power your Claude Code usage

Current session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)
Current week (all models): 75% used · resets Dec 8, 7pm (Europe/Madrid)
```

The Budget Manager runs this **before starting each run** and at least every 5 minutes while runs are active. It parses the session % and weekly %, plus their reset times, and stores them in SQLite.

- The text format is not a documented API. The parser must be strict and covered by tests, and if parsing fails koi falls back to safe behaviour: 1 agent at a time, plus back-off after a limit error.
- `/usage` also lists what used the most (subagents, MCP servers, long sessions). koi shows this in `/cost`, because it's a free hint for cutting token use.

#### Behaviour

- **Throttle:** `allowed_parallel` shrinks as `session %` or `week %` approaches `1 - reserve_for_me`. Example with `reserve_for_me: 0.3`: full speed below 50 %, 1 agent between 50 % and 70 %, none above 70 %. The thresholds can be set in config.
- **Pause:** when no agent is allowed (or a run ends with a usage-limit error), active runs stop cleanly. Branches are already pushed at each commit. Tickets go to `paused` with the **reset time read from `/usage`**, and Telegram says something like "Session limit at 70 %, resuming at 15:10."
- **Resume:** at the reset time, the coordinator runs `/usage` again (free). If there's room, paused tickets go back into the queue. The interrupted stage restarts from its handoff plus the branch state, optionally continuing the same Claude session with `--resume <session_id>`.
- **Reboot or crash of the host:** `run.sh` always writes `out/exit_code`. A run that is gone with neither that file nor a `result.json` was killed from outside, so it is marked `interrupted` (`host_restart`), its work is saved, and the stage restarts without counting an attempt. Three such runs in a row count as a failure.
- **Weekly limit:** this is treated like the session limit, but it can mean pausing for days. Telegram says so clearly, and offers `/resume --force` for users who accept eating into their own share.

#### Two billing shapes for subscriptions

Anthropic announced that from 2026-06-15, Agent SDK and `claude -p` use on subscription plans would come from a **separate monthly credit** (equal to the plan price, billed at API rates) instead of the interactive limits. Some versions of the official help article say the change was **paused**. On 2026-12-08, `/usage` for a Max account showed the normal session and weekly percentages, so headless use still counted against them at that point.

koi supports both shapes, and `/usage` tells it which one applies:

| Shape | Limit | koi behaves like |
|---|---|---|
| Shared limits (seen 2026-12-08) | Session % + week %, with reset times | The throttle and pause rules above |
| Separate monthly credit | Dollars, monthly reset | API mode, with the credit as the monthly cap and run costs from `total_cost_usd` |

#### What the terms allow

From the [Claude Code legal and compliance page](https://code.claude.com/docs/en/legal-and-compliance), checked 2026-12-08:

- ✅ An end user may sign in to the **unmodified Claude Code binary** with **their own** subscription. koi only ever runs the real `claude` binary, in the user's own containers, with the user's own login.
- ❌ Third parties may not offer Claude.ai login in their apps, route requests through other people's Free, Pro, Max or Ultra credentials, or "collect, store, or intermediate Claude.ai credentials or session tokens". koi never handles anyone else's login. The token stays in the user's own `.env` or Kubernetes Secret on the user's own machine.
- ⚠️ "Advertised usage limits … assume ordinary, individual usage." The defaults (`max_parallel: 2`, `reserve_for_me: 0.3`) are deliberately modest, and the README says so.
- 🏢 Companies, or anyone offering koi to others as a product or service, use **API keys** under the Commercial Terms.

The README must state these rules plainly. Re-check the terms before each release, because Anthropic has changed them several times in 2026.

---

## 8. Token-efficiency rules

These are built into the design, not left as advice:

1. The Engine uses no tokens. Only failures, `auto` choices and summaries reach the Brain, and those use Haiku.
2. Each role has a default model. The ticket's size and risk pick the model (§18, Models).
3. Fresh session per run, plus a handoff of 40 lines or fewer, plus a project summary of one page or less.
4. The reviewer gets the diff and the plan, not the whole repo.
5. `--max-turns`, timeouts and per-ticket caps on every run.
6. Fail fast on repeated failure (same error twice → human).
7. Role prompts are stable for caching. Variable data goes in the user prompt, never the system prompt.
8. Agents never talk to each other directly. They communicate only through tickets and handoffs.
9. **Cost per ticket is always visible** (Telegram `/cost`, dashboard). This is how we check that koi really is efficient.

---

## 9. Runners

**Executors.** A runner only starts `ctx/run.sh`. The tool inside it is an *executor* (`src/koi/executors/`): `script(spec, root)` builds the command, `parse_usage(workdir)` reads cost/tokens afterwards, `needs` declares binary, env vars and billing mode. `RunSpec.tool` names it (`runs.tool` records it; NULL = claude). `claude` and `codex` (OpenAI Codex CLI, `codex exec --json`, no koi-managed env, cost 0.0 because Codex reports tokens only; it can drive a local model through the user's Codex provider config) exist, plus the stage-only `command`; `executors.get(name)` raises an error listing known names.


```python
class Runner(Protocol):
    def start(self, run: RunSpec) -> RunHandle: ...
    def status(self, h: RunHandle) -> RunStatus: ...
    def logs(self, h: RunHandle) -> Iterator[str]: ...
    def stop(self, h: RunHandle, grace_s: int = 30) -> None: ...
    def capacity(self) -> int: ...      # free slots right now
```

Both runners use the **same agent image** (`koi-agent`: Debian slim + git + Node + Claude Code CLI + gh + project toolchains).

### DockerRunner (default)

- One `docker run` per run, using the Docker SDK for Python.
- A named volume per run for `/work` and `/out`. It is cleaned up after the coordinator has collected the output.
- CPU and memory limits per container from config.
- `capacity()` = configured `max_parallel` minus the number of active runs.

### K8sRunner (opt-in, v2)

- One **Kubernetes Job** per run (`backoffLimit: 0`, because the coordinator owns retries, and `ttlSecondsAfterFinished`).
- **Scaling comes from the queue.** Ten ready tickets and budget for ten means ten Jobs; an empty queue means zero agent pods. No autoscaler needed for agents. On a cloud cluster, the cluster autoscaler adds and removes nodes as Jobs need them.
- Secrets come from Kubernetes Secrets. The coordinator runs as a Deployment with a ServiceAccount that may only manage Jobs and Pods in its own namespace.
- Shipped as a **Helm chart** with a **k3s quick start** for one machine.

---

## 10. Telegram

The bot talks **only to chat IDs in `telegram.allowed_chat_ids`**. Messages from anyone else are ignored and logged.

**Notifications** (each type can be switched on or off):
- Ticket needs you (`needs_human`, `ready_to_merge`), with the reason and the PR link
- Budget warning or cap reached; usage limit hit and resume time
- Daily summary: done, in progress, blocked, cost
- Run failures (optional, can be noisy)

**Commands:**

| Command | Does |
|---|---|
| `/status` | Active runs, queue, paused, waiting for you |
| `/goal <text>` | Create a goal → backlog ticket for the builder |
| `/ticket T-012` | Show ticket and latest handoff |
| `/approve T-012` · `/reject T-012 <why>` | Answer a `needs_human` question |
| `/pause` · `/resume` | All of koi (or `/pause T-012`) |
| `/cost [today\|month\|T-012]` | Spend and usage |
| `/stop` | Stop all runs now (kill switch) |
| `/summary` | Summary on demand |

Merging stays on GitHub. Telegram links to the PR but does not merge.

---

## 11. Trust and safety

| Risk | Protection |
|---|---|
| Agent breaks `main` | Agents push only to `koi/*` branches. Branch protection on `main`. **A human merges.** |
| Agent leaks or misuses secrets | Containers get only the login of their AI tool and a **fine-grained GitHub token for one repo** (contents and PRs). No host mounts except the run volume. |
| Prompt injection through ticket, issue or web text | Role prompts state that ticket text is data. Tool allowlists per role are enforced by the CLI, not by the prompt. Risky actions are not available to agents at all. |
| Risky actions (deploy, delete, spend, contact people) | Not in any role's allowed tools. If a plan needs one, the agent sets `needs_human`. |
| Runaway cost or loops | Max turns, timeouts, per-ticket, day and month caps, same-failure rule, `/stop` kill switch. |
| Strangers controlling the bot | Telegram allowlist by chat ID. |
| koi editing its own safety rules | Changes to `roles/`, `koi.yaml` defaults, or code under `coordinator/budget` and `coordinator/safety` are **always** `needs_human`, even after the human merges. |

The ability to give more autonomy (for example auto-merge for docs-only changes) comes later. It will be opt-in, per path, and off by default.

---

## 12. Configuration

One file, `koi.yaml`:

```yaml
project:
  name: koi
  repo: git@github.com:<you>/koi.git
  board: ~/.koi/projects/koi/board
  default_branch: main

billing:
  mode: subscription          # or: api
  max_parallel: 2
  reserve_for_me: 0.3

runner:
  kind: docker                # or: kubernetes
  image: ghcr.io/<you>/koi-agent:latest
  cpu: "2"
  memory: 4Gi

limits:
  max_turns: 40
  run_timeout_min: 45
  max_attempts_per_stage: 2

roles:
  builder:    { model: auto,   max_parallel: 2 }
  uiux:       { model: sonnet, max_parallel: 1 }
  reviewer:   { model: sonnet }

telegram:
  allowed_chat_ids: [123456789]
  notify: [needs_human, ready_to_merge, budget, usage_limit, daily_summary]
  daily_summary_at: "21:00"
```

Secrets (`ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`, `GITHUB_TOKEN`, `TELEGRAM_BOT_TOKEN`) go in `.env` files (`~/.koi/config/secrets.env`, shared, and `~/.koi/config/projects/<project>.env`, which overrides it; the real environment overrides both), never in `koi.yaml`.

---

## 13. Repository layout

```
koi/
  coordinator/
    engine.py          # state machine + scheduler
    brain.py           # the few AI calls
    budget/            # api.py, subscription.py
    board.py           # read/write markdown tickets
    store.py           # SQLite
    safety.py          # path rules, risk flags
  runners/
    base.py            # Runner protocol
    docker.py
    kubernetes.py
  notifier/
    telegram.py
  agent-image/
    Dockerfile
    entrypoint.sh      # builds the claude -p call from env, writes /out
  roles/
    builder.md  uiux.md  reviewer.md
  deploy/
    compose.yaml
    helm/koi/
  cli.py               # `koi up | down | status | goal "..."`
  koi.example.yaml
  tests/
  DESIGN.md
  README.md
```

Stack: Python 3.12, `uv`, `pydantic` (config), `watchfiles` (board watcher), `docker` SDK, `kubernetes` client, `python-telegram-bot`, SQLite. Agents run the **Claude Code CLI** in headless mode inside the container. The CLI already gives tool allowlists, sessions, `--resume` and cost in its output, so koi doesn't re-implement an agent loop.

---

## 14. Roadmap

### v0: "it runs one ticket end to end" (local, Docker)
- Board reader/writer, ticket state machine, SQLite store
- Agent image and entrypoint; DockerRunner
- builder → reviewer on a single ticket
- Cost recorded per run; `koi status` on the command line
- **Done when:** a ticket written by hand goes from `planned` to `ready_to_merge` with a PR on GitHub and no human help.

### v1: "it runs on its own and tells you"
- Scheduler with parallel runs, dependencies, priorities and per-role limits
- Loop and failure rules; Brain triage
- API budget caps; subscription pause and auto-resume
- Telegram bot (notifications and commands)
- **Done when:** koi works through a goal of about 5 tickets overnight, survives a usage-limit pause, and you follow it all from your phone.

### v2: "you can see it and scale it"
- Local web dashboard: board view, live agent logs ("agent chat"), cost, CPU/RAM, on/off
- K8sRunner, Helm chart, k3s quick start
- **Done when:** switching `runner.kind` to `kubernetes` runs the same goal with N agents at once.

### v3: "it builds itself, and others can use it"
- koi's own backlog is worked by koi
- One-command install, docs, example projects, the YouTube video
- Adapters (optional): GitHub Issues and Jira boards; Slack and Discord notifiers

---

## 15. Open questions and risks

1. **Subscription terms change.** The rules were checked on 2026-12-08 (see §7). Re-check them before every release, and watch whether the separate monthly credit for headless use comes back.
2. **`/usage` text format.** It is readable text, not a documented API, so it can change with any Claude Code update. Use a strict parser with tests, and fall back safely when parsing fails. Also capture what a run's output looks like when it hits a limit mid-run (ticket T-010).
3. **Parallel branches conflicting.** Two tickets touching the same files. First approach: the builder marks file areas in each ticket, and the scheduler avoids running overlapping tickets at the same time. (T-067 relaxed this: `touches` is now a preference plus a cap, `limits.max_same_file`, and overlapping tickets merge later. T-389: the cap is 1 for new projects, Merging counts too, and `src/koi/same_files.py` owns the rule.) Later: rebase and retry. (Implemented in T-004: optional `touches` on tickets, overlap-aware scheduling, and sync sends branches that no longer merge cleanly back for a rebase.)
4. **Is `/usage` per account or per machine?** The percentages look account-wide, but the "what's contributing" list says "sessions on this machine only". Containers on the same account should see the same percentages. Check this in T-010.
5. **Checking UI apps.** The agent image has a headless browser (`koi-shot`); emulators are missing, so web and CLI projects only.
6. **Project summary drift.** If it gets out of date, agents get confused. The builder corrects it when it is out of date.

---

## 16. First tickets (to bootstrap koi)

These are written by hand. Once v0 works, koi picks up the rest.

| ID | Title | Depends on |
|---|---|---|
| T-001 | Project skeleton: `uv`, package layout, CI running tests | — |
| T-002 | Config loading (`koi.yaml` + `.env`) with pydantic | T-001 |
| T-003 | Board: parse and write ticket markdown with front matter | T-001 |
| T-004 | Store: SQLite schema for runs, costs, events | T-001 |
| T-005 | Runner protocol + DockerRunner | T-001 |
| T-006 | Agent image + entrypoint (`claude -p`, writes `/out`) | — |
| T-007 | Role files | — |
| T-008 | Engine: state machine + single-ticket pipeline | T-003, T-004, T-005 |
| T-009 | `koi` CLI: `up`, `down`, `status`, `goal` | T-008 |
| T-010 | Usage reader: parse `claude -p "/usage"` (session %, week %, resets) with tests; capture what a run looks like when it hits a limit | T-006 |

---

## 17. Implementation notes (v0, 2026-12-08)

Where the first implementation chose differently from the sections above, and why:

| Topic | Plan | v0 does | Why |
|---|---|---|---|
| Dependencies | docker SDK, kubernetes client, watchfiles, python-telegram-bot, pydantic | **Only PyYAML.** Docker through the `docker` CLI, Telegram through the Bot HTTP API (`urllib`), config as dataclasses | Easier install, fewer things to break |
| Board watching | File watcher | The engine re-reads the board every tick (5 s) | Tickets are tiny. Simpler, and no tokens either way. |
| Git and secrets | Agents push their branch | **The coordinator does all git work on the host.** It prepares each run's checkout from the host repo, collects the branch afterwards, and pushes only after tests pass | Agent containers never hold a GitHub credential. Pushing uses your normal git login; `GITHUB_TOKEN` is needed only to open PRs (otherwise koi sends a compare link). |
| Runners | Docker, Kubernetes | Docker plus a **LocalRunner** (`runner.kind: local`) that runs `claude` on the host with your normal login | You can try koi in 5 minutes without Docker or a token. It's less isolated, and the docs say so. Kubernetes is still on the roadmap. |
| Brain | Haiku triage of failures | Plain rules only: retry up to `max_attempts`, then `needs_human` | Zero coordinator tokens. Brain triage is a backlog ticket. |
| Run limits | `--max-turns` | `--max-turns`, a wall-clock timeout, and in API mode `--max-budget-usd` (whatever is left of the ticket budget) | The CLI enforces the cap itself |
| Prompt caching | Stable role prompts | Stable role prompts via `--append-system-prompt-file`, plus `--exclude-dynamic-system-prompt-sections` and `--strict-mcp-config` | Better cache reuse across runs, and no stray MCP tools loaded |
| Paths | `~/.ai-factory` | `~/.koi/` (or `KOI_HOME`) split in three, all from `koi/paths.py`: `config/` (`koi.yaml`, `secrets.env`, `projects/<n>.yaml`, `projects/<n>.env`), `projects/<n>/` (human-readable `board/`, `brain/`), `state/` (`koi.db`, `state.json`, `koi.pid`, `install.json`, `requests/`, `logs/`, `projects/<n>/koi.db`, `projects/<n>/runs/`) | Config, human files and machine state are separate, so the human parts are easy to back up or open in Obsidian. |

A run's workdir (`~/.koi/state/projects/<project>/runs/<id>-<ticket>-<role>/`) holds `ctx/` (ticket, handoffs, summary, diff, prompts, `run.sh`), `out/` (`handoff.md`, `result.json`, `stream.jsonl`, `stderr.log`) and, while it runs, `repo/` and `home/`. `koi logs` renders `out/stream.jsonl` as a readable transcript.

---

## 18. Autonomy, many projects and the dashboard (2026-12-08)

The goal is that the human only brings ideas.

| Area | Decision |
|---|---|
| No planner role (T-555) | The first plan had a planner that wrote a plan for a programmer. The `default` workflow never used it, so it is gone: the builder plans, splits, re-plans and closes "not a bug". A planning stage of your own is a normal custom role. |
| No programmer role (T-556) | The builder does its work. `role: programmer` stays the value of tickets and means the builder (`run_role` in `engine_parts/common.py`). |
| No tester role (T-553) | koi runs `commands.verify` on the merged code of every merge, so no agent repeats the full suite. A test step with an agent is a role of your own (`docs/workflow.md`). |
| Who decides | The builder is the product owner. Agent questions (`needs_human`) and tickets stuck after `max_attempts` failures or `max_bounces` rejections go back to the builder with a coordinator handoff explaining why (up to `max_replans`). A human is asked only when the builder can't continue, or for `human_only` questions: money, security, legal, privacy, irreversible or public actions. |
| Merging | `git.auto_merge`: the merge happens in a scratch checkout of the **latest** base (`--no-ff`, message starts with the ticket id). `git.verify_command` runs on the merged tree in the agent image (no credentials). The base is `git.work_branch` (default `koi/dev` for new projects; legacy `base_branch` configs have work == `release_branch`). A missing work branch is created from `git.release_branch` on the first tick and before each merge, and pushed if there is a remote; an existing one is never reset. Releases to the release branch are a separate step (see Releases). Then a normal (never forced) push of the work branch, branch deletion, and a fast-forward of the host checkout if it is clean and on the base. A failing check is a "bounce" back to the builder, with the details in a handoff. A merge conflict is not a bounce (it is not the builder's fault): conflicts only in `CHANGELOG.md` or `merge=union` files are resolved by the coordinator (`git merge-file --union`); others escalate cheaply (T-069, `limits.conflict_resolver`): `gitops.merge_keep_conflict` leaves the scratch checkout mid-merge; `conflicts.apply_rules` (no AI) handles union files, `git.conflict_rules` and lockfiles (base side + regenerate via `runner.run_command`, skipped when the tool is missing); what remains goes to a `resolver` run started directly by `Engine._start_resolver` (honours pause, the budget gate and `roles.resolver.max_parallel`, else the merge is retried at the next sync) whose `repo/` IS the moved merge checkout and whose `ctx/` holds only `conflicts.md`, `tickets.md`, `prompt.md`, `system.md` (no `_common.md`). `_finish_resolver` checks one merge commit of (base, branch) without markers, then `_merge_from` continues with the remaining group members, `verify_command` and the push. A failed try or failed verify pushes nothing and retries one tier up (`RESOLVER_TRIES` = 2, state key `resolver:<ticket>`); then the builder rebases and the conflict counts in `conflicts`, which escalates to `needs_human` at `limits.max_conflict_retries` (default 3). `_check_conflicts` skips review/testing tickets when auto_merge and the resolver are on (merge() handles them); otherwise `_conflict(t, why, base_sha)` keeps `conflict_base:<id>` and does not count a conflict whose base sha changed since the last one (`conflict_races:<id>`, cap 3x the limit -> `needs_human`) (T-186). Changes outside the hunks (`conflicts.extra_changes`) set `resolution_extra` and add a `Resolution diff` handoff; merges are final, so this never blocks. Each resolution is a `conflict` event. `koi init`/`koi project new` add `CHANGELOG.md merge=union` to `.gitattributes`. |
| Integrate early | `git.integrate_early` (default true): at the end of `Engine.merge`, `Engine.integrate_early` calls `gitops.update_branch` for every other ticket with a branch in in_progress/review/testing/ready_to_merge/needs_human/paused: in a scratch workspace it merges the work branch INTO the ticket branch (merge, not rebase, so pushed history stays valid; a branch with no own commits is fast-forwarded), resolves union files, then moves the host branch forward only (`advance_local_branch`) and pushes it without `+` or lease when it is already on the remote. A real conflict changes nothing and sets `conflict_with_base` (cleared on the next clean update or merge). Tickets with an active run are skipped and kept in the `integrate_pending` state key; `check_runs` retries them right after their run finishes. Status never changes: review/test results stay valid because `verify_command` runs on the merged code at merge time. Every failure is only an `integrate_*` event; the triggering merge has already succeeded. |
| Releases | `Engine.release` (CLI `koi release`, Telegram `/release`, or `auto_release` in the tick after scheduling) works in a scratch checkout of the work branch: merge release-branch-only commits (hotfixes) back as `Merge <release> (<last tag or sha>) into <work>`, abort on a real conflict; version from `CHANGELOG.md` `## Unreleased` (BREAKING major, add/new/feat/support/introduce minor, else patch; first `0.1.0`; `--version` must be greater); `koi/release.py` (pure) bumps `pyproject.toml`/`package.json`(+lock via npm)/`Cargo.toml` and rolls the changelog; commit `Release prep vX.Y.Z` on the work branch; check the release branch is an ancestor; one `--no-ff` merge commit `Release vX.Y.Z` (body = changelog notes) of the work tip onto the release tip, so `--first-parent` lists releases and both branches end identical; `verify_command` on that merge commit; annotated tag on it; one `git push --atomic` of release branch, work branch and tag without `+` or lease, so the remote only accepts fast-forwards (local-only repos: forward-only `update-ref`/`merge --ff-only`). Nothing is published before every step passed; a refused push deletes the local tag. Auto: `git.release: auto`, no active runs, tickets in the `unreleased_tickets` state key (appended when koi merges or sees a merge on the remote, cleared on release), and a release rule fired (idle, hotfix, a finished feature, or `release_every`; feature and `release_every` after `release_debounce_minutes` without a merge; only an incomplete `ships_with` group blocks). Failures set `release_failed_at` (retry after `remote_sync_minutes`) and notify once per distinct message, so there is no retry storm. |
| Self-update | `git.self_update` (koi's own repo only): after a merge has fast-forwarded the checkout koi runs from, the supervisor checks that the new code imports, runs `python -m koi smoke` with it (read-only: no DB, no migration, no mkdir; JSON status of every project's config and board) and requires every project it has loaded to report `ok` (otherwise: no restart, one `error` notice per checkout HEAD, old code keeps running; 60 s timeout), then exits its loop and `exec`s itself. Agent containers keep running and the new process adopts them from SQLite. When install.sh installed koi (`~/.koi/state/install.json`), the supervisor first runs `koi update` logic (`koi/lifecycle.py`: latest semver tag or `main`, the recorded uv/pipx/venv method, image rebuild only on a `koi.code` label change) instead of relying on the checkout. With `work_branch != release_branch` only a successful `release()` triggers it (merges land on the work branch), and only when koi's checkout is on the release branch at the release commit. |
| Install lifecycle | `koi update` / `koi system uninstall` (`koi/lifecycle.py`): pure planning (source selection, install argv, ordered uninstall `Step`s) plus executors with an injectable `run`, so tests need no Docker, network or pip. Uninstall deletes only paths inside `~/.koi` or the recorded `koi` path and keeps `~/.koi` unless asked. |
| Models | `models.small/medium/large` (default haiku/sonnet/opus). The builder writes `complexity` and `risk` (`normal|sensitive`) per ticket. A sensitive ticket gets at least the medium tier for every role (so its reviewer is never on the cheapest model); after a replan caused by a model-quality failure the failing role keeps its tier as a floor (`min_tiers[role]`, T-290; the old `min_tier` is still read), which steps one tier down after each success; other failures reset to normal routing. Only model-quality outcomes count for escalation and floors (T-335): infra outcomes (`infra`, `start_failed`, `host_restart`, `stopped`, `limit`, `no_credential`, start exceptions) go through `Engine._infra_fail` (no attempt, no judging, 3 in a row to a human) and `Engine.drop_infra_floors` removes floors that came only from them (no finished or non-infra failed run of that role) once per process; `koi retry` resets `infra_failures`. `models.routing[role][complexity]` gives a tier. `models.quality_bias` (T-388, `src/koi/quality_bias.py`; default `quality`) puts builder and reviewer on the large tier for medium and large tickets, and learning never goes below it there, except for the explored share (T-581); explicit routing wins. The table below the bias gives the builder the medium tier for every size, so `cost` and `balanced` really build medium tickets there. Each failed attempt, rejection or replan for that stage adds one tier, up to the top. Roles can still pin a model. Learning (T-075, `models.learning`, `src/koi/modelstats.py`): the engine judges runs (`runs.quality` 1/0/NULL: bounce, replan, failure, merge-time failure → 0; merged without trouble → 1; interrupted runs are never judged) and `Engine.choose_model` picks the cheapest tier whose recency-weighted success rate is within `max_worse` of the best (≥ `min_samples` each), with a small `explore_rate` of trying one tier down. Sensitive tickets never go below the default; escalation and the kept floor lift the tier, mark the run `runs.escalated` and keep it out of the stats (as are out-of-turns runs); the reason is stored in `runs.model_reason`. T-358: the last allowed attempt always runs one tier up (`_tier_index`); a stall (out of turns, no progress) raises the role's floor one tier for the next run (`_stall_escalation`, ticket meta `floor_why[role]` says why), and a re-plan with "without progress" keeps it. T-580 (`src/koi/fix_rounds.py`): a review whose `finding_kinds` are all small leaves `fix_round` (`run`, `kinds`) on the ticket, and `_model_plan` gives the next build run the medium tier instead of the large one, once per plan; such runs (`small fix:`) stay out of the learned scores and of `escalation.origin`. T-581: the first build of a lifted medium ticket of normal risk explores the medium tier with chance `explore_rate` (`_first_normal_build`, `choose(explore_lifted=)`), until that tier has `min_samples` judged runs; a retry goes to the strongest tier, without a cheap fix round, and the default never switches by itself. |
| Docs | All coding roles must update the README, `docs/` and help text, plus `CHANGELOG.md` (`## Unreleased`). The reviewer requests changes if they're missing. The builder's acceptance criteria always list docs. |
| Scheduling order | `Engine.candidates()` sorts by: bug first (T-130), then priority (1 before 5), then `Workflow.depth(status)` descending (closer to done wins only ties; stage index counted from `planned`; backlog, planned and unknown statuses are 0), then the `touches` preference, then number. T-132 had put stage before priority; T-232 reversed that so priority comes first. Only the order changes; per-role and budget limits are unchanged. |
| Many projects | `Supervisor` owns one `Engine` per project. `max_parallel` in `~/.koi/config/koi.yaml` caps agents across all projects. Subscription projects share **one** `SubscriptionBudget` (usage limits are per account) and pause together, with one notice. API projects keep their own caps. Projects at equal priority are interleaved fairly. |
| Requests | The dashboard may run in a container, so host-side actions (create or add a project, stop runs) are written to `~/.koi/state/requests/*.json`. The supervisor executes them and writes results to `requests/done/`. |
| State | The supervisor writes `~/.koi/state/state.json` every tick: supervisor health, usage windows, gate reason (`gate`) and structured `gate_info` (kind, allowed, max, message, reason, resume_at, setting; null when no gate applies), and per-project state (working, waiting, paused, blocked, idle). Changing to *idle* sends one "no more work, send an idea" notice. |
| Dashboard | `koi.web.server` (stdlib `http.server`, JSON API) plus one static page. It runs in a `python:3.12-slim` container labelled with a hash of the code, rebuilt when the code changes. `~/.koi` is mounted at the same path. Published on `127.0.0.1` only, it rejects non-localhost `Host` headers (DNS rebinding), and every POST needs the per-start token embedded in the page. |

## 19. Layout migration (2026-12-09)
The move from the flat `~/.koi/<project>/` layout to `config/ projects/ state/` is done by `koi/migrate.py`, called from `cli.main` before any command reads config, except `koi down` (it must be able to stop an old koi that blocks the migration, so it also reads the old `koi.pid`) and `koi doctor` (it reports leftovers, it does not change them). It checks first (live `koi.pid`, runs whose process or container is still alive, existing targets) and only then moves, so a refusal leaves the old tree untouched. Config files are backed up to `state/backup-*.tar.gz` first. A `running` row whose runner handle is gone (koi crashed, machine rebooted) does not block: nothing could clear it otherwise, since only a running koi reconciles lost runs. It stays `running` with its rewritten workdir, so the new koi's `check_runs` treats it as a lost run; a row with no handle never started and is marked interrupted directly.

## 20. Fallback tool while the usage gate is closed (T-177)

When `budget.gate().allowed == 0` the engine (and the supervisor, per project) first starts the candidates for which `fallback.choose(..., gate_closed=True)` names a tool (respecting `max_parallel`), through `try_start(..., tool_override=tool)`, then pauses for the rest as before. While `paused_until` is in the future only command stages and fallback-eligible stages are candidates, so the pause is not re-announced each tick. Fallback runs skip the Claude gate, record `runs.tool` and `runs.fallback = 1` (nullable column added by the store's ALTER list), and are excluded from `modelstats.scores`. "Usage limit hit" paths and failed-run retries are unchanged: a retry uses the stage's primary tool.
