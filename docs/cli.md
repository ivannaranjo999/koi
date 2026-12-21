# Commands and Telegram

The `koi` command reference, interactive mode and Telegram.

## Commands

| Command | What it does |
|---|---|
| `koi up [-d]` · `koi down` | Start or stop koi for **all** projects (`-p NAME` for one). Stopping keeps the work; `koi down` also stops the dashboard container (`koi dash` starts it again). |
| `koi service install\|uninstall\|status` | Start koi at login via a systemd user unit (Linux) |
| `koi update [--version X.Y.Z]` · `koi uninstall [--purge] [--dry-run]` | Update koi (install.sh installs), or remove it (see Update and Uninstall above) |
| `koi mcp usage [NAME] [--period today\|week\|month] [--json]` | MCP usage per server and tool (calls, error rate, average result tokens, estimated tokens and cost share) and hints for enabled-but-unused servers; see [settings](settings.md). |
| `koi mcp test [NAME]` · `koi mcp status` | `test` probes NAME (or every enabled MCP server) without any AI call, records the result and prints one line each (`✓ docs  ok  412 ms  7 tools`, or `✗ gh  down  auth: HTTP 401 — check the token`); exit 1 if one is down. `status` shows the stored results (state, latency, tools, age, last error; `never checked`) without probing. `koi mcp add/edit` probe the server afterwards (a failure only warns; `--no-test` skips). `-p NAME` picks the project. |
| `koi idea "…"` | Give a project an idea (`-p NAME`, or run it inside the project's repo); `--bug` marks it as a bug or hotfix |
| `koi project list` · `new NAME --idea "…"` · `add PATH` (same questions and flags as `init`) | Projects. `new` creates a git repo under `projects_root`. |
| `koi init [repo] [--yes] [--auto-merge] [--verify CMD] [--branch B] [--runner docker\|local]` | Set up koi for an existing repo: asks short questions, checks the setup, prints NEXT STEPS |
| `koi dash [--local\|--stop]` | Dashboard |
| `koi status` · `koi show T-3` · `koi logs T-3` | Board, one ticket, an agent's transcript |
| `koi queue [--json]` · `GET /api/queue?project=<n>` | What runs now, what is next and what waits, each with its reason, from the queue snapshot koi saves every tick (no AI). `--json` prints the raw snapshot; see [docs/queue.md](docs/queue.md) |
| `koi why release` | The latest release checks with their exact input (merged tickets, `## Unreleased` lines, the model prompt when it was asked) |
| `koi why T-3` · Telegram `/why T-3` | Why koi did what it did: the latest decisions for a ticket in plain words (`koi show` and `koi status` also list the latest; the dashboard has a Decisions panel and a drawer section; `GET /api/decisions?project=&ticket=&limit=`) |
| `koi retry T-3 [--note "…"]` · `koi done T-3` | Send a ticket back to work, or close it |
| `koi pause [T-3]` · `koi resume [T-3] [--force]` | Pause a project or one ticket |
| `koi release [--version X.Y.Z]` | Release the work branch: version bump, changelog, `Release vX.Y.Z` commit, verify, fast-forward the release branch, tag, push (see Releases above) |
| `koi config` · `koi config get\|set\|unset KEY [VALUE]` · `list [--group G]` · `edit [FILE]` · `path` | Show and change settings safely (interactive menu without arguments; see Configuration) |
| `koi role list` · `edit NAME` · `diff NAME` · `reset NAME [--yes]` | Per-project role prompts: list built-in, override and custom roles, edit one in `$EDITOR` (copies the built-in first), show its diff, or reset it (see Agent roles above) |
| `koi workflow show` · `edit` · `preset standard\|solo\|strict\|docs-only` `[--move-to STAGE]` | The project's pipeline: print its stages and whether they are valid; edit it in `$EDITOR` (saved only when valid); or switch to a preset. Removing a stage that has tickets needs `--move-to STAGE` (the tickets move, each with a log line; nothing is deleted); refused while the engine runs one of them (see Configuration) |
| `koi digest [--mark]` | Plain-text digest (free, no AI): tickets merged since the last digest (default 24 h), unreleased count, cost, what needs you, when koi resumes, what runs first, and a week-usage forecast; `--mark` makes now the start of the next digest. koi also pushes it (event log + Telegram) when it pauses for usage, and daily after 08:00 local time (at most every 20 h, only if something merged, cost money or needs you); the dashboard shows it on the project card while paused |
| `koi models [--role R] [--json]` | Learned model scores per role (judged/total runs, success rate, average cost and tokens) and which model koi would pick now, with the reason (free, no AI); the dashboard has the same under the Models tab and shows each run's model reason (`koi show`, runs list); also prints the multi-agent overhead section (same as `koi cost --overhead`; not filtered by `--role`) |
| `koi jobs list [--json]` / `koi jobs show NAME` / `koi jobs run NAME` | Routines (free housekeeping, no AI; idle jobs and others): `list` shows each routine's status chip (ok, off, failing, overdue, never ran), schedule, why it is off,  `show` adds details and history; `koi doctor` (warning) and the digest (section "Routines needing attention") flag overdue, never-ran or failing ones. Per job: last run, next run and result; `run NAME` runs one now (exit 1 for an unknown or disabled job, while an agent is active, or when the job fails). The dashboard Maintenance tab lists every routine with status chips and a confirmed Run now |
| `koi usage` · `koi cost [today\|week\|month] [--overhead [--json]]` · `koi doctor` | Usage (free), spend per role, cost per ticket (highest first, with run count), the 5 most expensive runs (run id, ticket, role, model, turns, cached tokens, cost; `-` when not recorded), merge conflicts by kind with their cost, an `MCP (estimated)` line with the top tickets by MCP tokens (only when MCP was used), and average tokens per run with and without the brain; the dashboard's Runs tab shows the last 7 days of it as a panel (hidden without data) and brain housekeeping appends one `Weekly overhead:` line (totals, split vs unsplit cost, cache re-read share) to the brain Log every 7 days; `--overhead` instead prints the multi-agent overhead report (no AI, also in `koi models`, and under `overhead` in `koi models --json`): tokens, cache-read share of input and turns per ticket and stage, turns before the first edit (from the run's `stream.jsonl`, `n/a` when missing), split (parent plus children) against unsplit tickets (cost, bounces, quality), the merge verify minutes saved by reusing a koi check (`verify_saved_min` in JSON; each merge decision records `timings` for fetch/merge, verify (from submit, so queue wait included) and push, shown as a `Merge timing` line by `koi why` and in the dashboard drawer; older merges show none), and tickets that ran at the same time with shared `touches` (union-merge files such as `CHANGELOG.md` are not counted, as in the scheduler) with the resolver runs and conflicts of those tickets; setup check (an `mcp <name>` line per MCP server used by a stage, from a real probe like `koi mcp test`: ok/slow, or down with the fix; the result is recorded; skipped when Docker or the image is missing; also validates every ticket file's header; with a subscription it tells apart a failed `/usage` read, a `/usage` text it does not understand (`koi usage --full` shows it) and a window whose reset time is unknown, the last two non-blocking) |

A wrong or missing argument prints the usage line, koi's error, then what can be done: the choices of the argument with one line each (for example `koi service` explains `install`, `uninstall` and `status`), or the list of commands for an unknown command, and `More: koi <command> -h`. An unknown ticket also says how to list the ticket ids. Exit codes are unchanged (2 for usage errors, 1 for other errors).

### Interactive mode

Run a command in a terminal **without** its required arguments and koi asks for them, with defaults in brackets:

- `koi idea` (or `goal`): project (if there are several and none is implied), title, details (end with an empty line), priority 1-5 (default 3), urgent? (= priority 1), then a summary to confirm. `--bug` (also on `koi goal`) creates the ticket with `kind: bug`; the default is `feature`.
- **Ticket kind:** every ticket has `kind: feature | bug | chore` in its front matter (missing or unknown values, as in older boards, read as `feature`). A human sets `bug` with `koi idea --bug`, the dashboard's "bug / hotfix" checkbox or its drawer's **Mark as bug** button (`POST /api/projects/{p}/tickets/{id}/kind`, body `{"kind": "bug"}`). The planner classifies each new ticket (`bug` only for fixes of existing misbehaviour) and stores it; a human's `bug` is never downgraded. Split parts without their own kind inherit the parent's kind.
- `koi show`, `retry`, `done`, `move`: pick a ticket from a numbered list (`move` then asks for the status; `retry` lists needs_human tickets first).
- `koi logs`: pick one of the recent runs.
- `koi project new`: name and first idea. `koi project add`: path (default: the current folder if it is a git repo). Without a terminal, with `--no-input` or with `--yes`, `koi project add` uses the current folder without asking, as before.

With all arguments given nothing is asked and the output is unchanged. When stdin is not a terminal (scripts, pipes, CI) or you pass the global `--no-input` flag (`koi --no-input retry`), koi never asks and a missing argument is the usual usage error (exit 2). Ctrl+C or Ctrl+D cancels with exit 130.

## Telegram

Get notifications and control koi from your phone.

1. Create a bot with @BotFather (`/newbot`) and copy its token.
2. Put `TELEGRAM_BOT_TOKEN=<token>` in `~/.koi/config/secrets.env`.
3. Send your bot any message, then open `https://api.telegram.org/bot<token>/getUpdates` and read `message.chat.id`.
4. Put that id in `~/.koi/config/projects/<project>.yaml` under `telegram.chat_ids: [123456789]` and restart koi.

Only chats in `chat_ids` are answered; others are ignored. koi checks for commands every tick (~5 s). Messages older than 10 minutes are skipped. Only one process may poll a bot: a webhook set on it makes `getUpdates` fail with HTTP 409.

| Command | What it does |
|---|---|
| `/status` | Board and state |
| `/goal <text>` | Add an idea |
| `/show T-3` | One ticket with its latest handoff |
| `/retry T-3 [note]` · `/done T-3` | Send back to work, or close |
| `/pause [T-3]` · `/resume [T-3]` | Pause or resume koi or one ticket |
| `/cost [today\|week\|month]` · `/usage` | Spend, usage |
| `/digest` | The digest now (does not reset its period) |
| `/release [X.Y.Z]` | Release now (same as `koi release`) |
| `/stop` | Stop running agents and pause koi |
| `/help` | Command list |
