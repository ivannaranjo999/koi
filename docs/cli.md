# Commands and Telegram

The `koi` command reference, interactive mode and Telegram.

## Commands

The command line is laid out like docker's: a few common commands, then groups that use the same verbs
everywhere (`ls`, `show`, `add`, `edit`, `rm`; `list`, `remove` and `delete` work too). `koi -h` lists
them grouped; `koi COMMAND -h` explains one. `koi` alone shows the status. Global flags work with every
command: `-p NAME` (the project; default: the one whose repo you are in), `--no-input` (never ask). Ticket
ids can be written `T-143`, `t143` or `143`.

A ticket id is `T-` and a plain number: `T-1`, `T-23`, `T-14233`. koi versions up to v0.13.5 filled small
numbers with zeros (`T-007`). Those tickets keep that id, because their branches, commits and runs carry it; new
tickets go on with plain numbers. Both are found by number: `7`, `T-7` and `T-007` mean the same ticket.

### Common commands

| Command | What it does |
|---|---|
| `koi` · `koi status [-a]` | [koi at a glance](#koi-status-and-koi-ls): state, busy agents, what needs you, problems with their fix, usage bars, what runs, what comes next and why it waits, how far each split idea is, the latest events (`-a` lists every open ticket instead of the first ones) |
| `koi up [-d]` · `koi down` | Start or stop koi for **all** projects (`-p NAME` for one) plus the dashboard. `koi down` also stops [kAI](kai.md). Stopping keeps the work. |
| `koi chat` | Talk to [kAI](kai.md), the assistant for using koi, in this terminal. Starts its container when needed (Docker and your Claude login). Ctrl-b, then d leaves without stopping it. Inside that container, commands that need this machine (`up`, `init`, `project new`, …) refuse and print what to run here ([list](kai.md#koi-commands-inside-the-container)). |
| `koi idea "…" [--bug] [-P 1-5] [--details "…"]` | Give a project an idea; the planner takes it from there. `--bug` marks a bug (released on its own as a hotfix). `--ready [--role R]` skips the planner (the ticket is already planned); `--depends T-1,T-2`, `--details-file FILE`, `--hotfix` (hotfix lane: branch from the release branch) set exact fields. |
| `koi ls [-a] [-s STATUS] [-P N] [--bug] [--parent ID] [-q] [--json]` | Tickets as a table (ID, priority, stage, NOW, title; from 100 columns on also kind and cost). NOW is [one short word](#koi-status-and-koi-ls) or the ticket it waits for. Open tickets only, the ones closest to done first; `-a` adds done and dropped ones, `-s dropped` lists only the dropped ones. Filters combine; `-s` and `-P` take several values (`-s testing,review`; status names as in `--json`). `-q` prints only the ids (for scripts), `--json` every field, with the whole sentence in `note` (`waits: Same-file cap`, `waits for your answer since 2026-12-23 10:00`). `--queue` prints the grouped queue view instead (running now, the merge queue with each ticket's position, stage and what it waits for, next up, waiting by reason; `--json` the raw snapshot; see [queue](queue.md)). |
| `koi show T-3` | A short card, at most 12 lines: title, the stages of the project's workflow with the current one marked, why the ticket waits (one short word, or the ticket it waits for), cost and runs, and the next step: a command when it needs you, else when it goes on by itself. `proof  missing` or `broken` appears only when the proof of the last coding round is not there. The look: [glance.md](glance.md#koi-show). |
| `koi show T-3 --full [-n N]` | Everything about the ticket: its file, files shared with tickets in flight, the latest handoff, the latest N decisions (default 5) in plain words with merge timing and resolver cost, and its runs with the model reason. **TIME** lists the steps in order (each run, with `try 2` when the role ran before, each merge, and `waiting` where nothing ran for a minute or more between two steps) with start, duration, outcome and cost, then the sums: `working` counts steps that overlap once, a running step counts up to now, and `-` means the time was not stored. koi does not store why a past wait happened, so it does not say. It ends with a **Proof** section: for the newest 3 runs that left proof, `run <id> <role> <time>`, then each file (text files as their first 20 lines, images as the full path to open), and `No proof: <reason>` when the latest coding round gave a reason instead; `Proof: none yet` when there is neither. `-n N` alone also prints everything. |
| `koi why T-3 [--limit N]` | Why it waits, in full: the sentence from the last [queue](queue.md) snapshot, when it ends, the setting that changes it with its value (usage waits also show the usage bars), or what you are asked and the command for it. Then its decisions, newest first (default 10). |
| `koi why usage` · `koi why release` | How many agents koi runs now and why, the usage windows and every setting that changes it (one line when koi is stopped); the release decisions with their exact input |
| `koi show release` · `koi show summary` | What waits for a release, the last release and the latest release decisions; the project summary agents read |
| `koi logs T-3` · `koi logs RUN` | What an agent did, in plain sentences: its own words, below them its steps and what it thought before them (`Thinking: ...`, one shortened line each; `!` marks what went wrong, with the reason), and a header with the phase, time, cost and model. Works while the run goes on, and until koi deletes the run's folder (`runs.keep_days`). Without an argument, in a terminal: pick one of the recent runs |
| `koi logs RUN --full` | The same with every thought in full. Claude gives a summary of its thinking, not the thinking word for word; runs started before koi asked for it (T-394) have no thoughts to show |
| `koi logs RUN --raw` | The same run with every tool call as the agent sent it (`think` lines are shortened; `--raw --full` prints them whole) |
| `koi logs --list [T-3] [-n N]` | Recent runs (number, ticket, role, status, cost, start), newest first, without a question; default 15 |
| `koi logs --events [T-3] [-n N]` | Every event koi recorded (time, ticket, kind, whole text), also the internal ones `koi status` leaves out; newest last, default 15. A pacing or budget message that only changes its numbers, and the summary of skipped ideas, come at most once an hour |
| `koi edit T-3 [-P N] [--kind bug\|feature\|chore] [--title "…"] [--without T-1] [--status S]` | Change a ticket, like the dashboard's ticket actions. The priority changes only while the ticket is backlog or planned. `--status done` closes it; any other status moves it (a workflow's own stage ids work too). Closing it [stops its agent](#closing-or-pausing-a-ticket). `--without T-1` takes T-1 out of what the ticket waits for and merges with. |
| `koi retry T-3 [--to STAGE] [--note "…"]` | Send a ticket back to work, usually after Needs you. `--note` is how you answer an agent's question; for a planner question with an id (`Q1`) use [`koi todo answer`](#answer-planner-questions). |
| `koi pause [T-3]` · `koi resume [T-3] [--force]` | Pause or resume a project, or one ticket. Pausing a project starts no new runs and lets the running ones finish; pausing a ticket [stops its agent](#closing-or-pausing-a-ticket). `--force` also ends a usage or budget pause: koi then checks the real Claude usage and pauses again only when it is still too high. |
| `koi drop T-3 [--reason "…"] [--parts\|--no-parts]` · `koi undrop T-3` | Say that a ticket [will not be done](#dropping-a-ticket), or put it back in Ideas. |
| `koi todo [-v] [--json]` · `koi todo done T-3 A1` · `koi todo apply T-3 A1 [-y]` | Needs you: [everything that waits for you](#what-koi-todo-lists). For what an agent asked a person to do (`A1`), `done` marks one done; `apply` writes the setting it asks for (after a confirmation), then marks it done. `koi todo show T-3 A1` prints one item in full. Rows of the pseudo ticket `DATA` are data paths for agents ([data](data.md#choosing-later-koi-todo)): `koi todo show DATA A1` lists them numbered, `koi todo apply DATA A1 [--only 1,3]` allows them, `koi todo done DATA A1` skips them for good. Rows of `RULES` are house rules agents propose: `koi todo apply RULES NAME [-y]` accepts one, `koi todo done RULES NAME` dismisses it for good ([house rules](roles.md#house-rules)). |
| `koi todo show T-3 G1` · `koi todo done T-3 G1` · `koi todo answer T-3 G1 "…"` | An [approval gate](workflow.md#approval-gates): look at it, say OK, or send it back with what to change. See [approval gates](#approval-gates). |
| `koi todo answer T-3 Q1 "…"` · `koi todo answer T-3 Q1` · `koi todo answer T-3 --defaults` | Answer a planner question: with text, in a prompt (Enter takes the default), or every open question with its default. See [answering planner questions](#answer-planner-questions). |

#### What koi todo lists

One table per kind. What holds other work comes first, then what holds only its own ticket, then what blocks nothing. The BLOCKS column says which:

- `T-166, parent T-145`: open tickets that cannot finish before this one, directly or through another ticket (`depends_on`, `ships_with`), and split ideas that stay open;
- `the next release`: koi's last release check waits for this ticket or for one behind it. Never said with `git.release: manual`, where you decide;
- `this ticket`: only the ticket itself waits;
- `nothing`: no work waits for it. `-v` and Telegram's `/status` say why, for example *koi goes on with the default*.

The kinds:


- approval gates (`G1`), see [below](#approval-gates);
- held tickets: every ticket in Needs you (`needs_human`), with the reason and the command that lets it go on;
- tickets that depend on a [dropped](#dropping-a-ticket) one, with the command that lets them go on without it;
- actions for a person (`A1`), and the rows `DEPLOY` (a failed deploy), `TOOLS` (a failed update of the agent tools), `DATA` (data for agents) and `RULES` (a [house rule](roles.md#house-rules) an agent proposes);
- planner questions (`Q1`), see [below](#answer-planner-questions).

The command for a held ticket depends on the reason. It is `koi retry T-3 --note "your answer"` when an agent asked something and `koi retry T-3` after a failure (a note is welcome there too). When a retry alone would stop at the same point, the command also removes the cause, for example `koi config set billing.per_ticket_usd 13 && koi retry T-3` for a used-up ticket budget. A ticket held only by its own planner question or blocking action shows as that `Q1` or `A1`, not twice. Answered, closed and paused tickets leave the list; a done ticket keeps its open actions, and a paused one its approval gate.

`-v` prints each item in full, with one line on what to do. `--json` prints one list of `{kind, ticket, id, title, text, command, waits, blocks, blocks_tickets, blocks_release, todo, since, why, how, default}`; `kind` is `gate`, `hold`, `dropped`, `question`, `action`, `deploy`, `tools`, `data`, `fetch` or `rule`, and `waits` says whether work is held, `blocks` is the sentence above and `todo` what to do.

`koi status`, `koi digest`, Telegram `/status` and the dashboard's Needs you show the same items with the same count. `koi status` says it in short in its YOU rows (`blocks T-166 +1`, `blocks release +1`, `blocks itself`, `blocks nothing`); failed deploys, data fetches and tool updates stand there as problems and block nothing. Telegram's `/status` lists the first five and the digest the first three, then how many more there are.

#### Approval gates

A ticket in an approve stage waits for your OK. `koi todo` lists these gates first: ticket, gate id, since when, branch and title. `-v` and `koi todo show T-3 G1` print the checklist, the branch and the paths of the latest screenshots.

- `koi todo done T-3 G1` says OK.
- `koi todo answer T-3 G1 "make the title smaller"` sends the ticket back to the agent with the text. Without text it asks in a terminal, and otherwise fails with `missing answer`. `--defaults` never answers a gate.

A ticket without an open gate, a gate already decided or an older gate id changes nothing (exit 1). `koi done`, `koi edit --status done` and `koi move … done` refuse while a gate is open. See [approval gates](workflow.md#approval-gates).

#### Answer planner questions

`koi todo` lists open [planner questions](workflow.md#planner-questions-and-assumptions) under the actions: ticket, question id, kind, question and default. A question that `waits` holds its ticket until you answer; for one that `goes on`, work has started on the default. `-v` prints each in full, with the time a ticket has been waiting for you.

- `koi todo answer T-3 Q1 "keep it"` stores the answer. A yes/no question takes `y`, `yes`, `n` or `no` (or its exact default).
- `koi todo answer T-3 Q1` asks in the terminal, with the default in brackets (Enter takes it). Without a terminal or with `--no-input` it fails with `missing answer`.
- `koi todo answer T-3 --defaults` takes the default of every open question. If one has no default, nothing is stored and koi names it.

An unknown ticket or question, or one already answered, changes nothing (exit 1). The command only stores the answer; a running koi acts on it at its next tick ([what an answer does](workflow.md#planner-questions-and-assumptions)). Questions of finished tickets are not listed, but you can still answer them: a different answer becomes a follow-up ticket.

### Closing or pausing a ticket

When you close a ticket (`koi edit T-3 --status done`, `koi done T-3`), pause it (`koi pause T-3`) or move it to
another status koi does not work on (e.g. `needs_human`), the running koi stops what works on that ticket within a
tick or two: its agent (any AI tool, any runner), its command stage, its full check and its merge tests. The same
holds for the dashboard, Telegram and kAI. The answer says so when something was running.

- The work so far is committed to the ticket's branch, its cost is recorded, and no failed attempt counts.
- The run's outcome, the ticket's log and the notification say why: `stopped: the ticket was closed`.
- `koi resume T-3` goes on from the saved branch. When you resume before koi stopped the agent, that run simply goes on
  and the ticket returns to where it was: Building when it is being built. A closed ticket does not start again by itself.
- A run that ends by itself at that moment keeps its result, but no next stage starts.
- Only your decision stops a run, never a status koi sets itself. When koi is not running, only the status changes.

### Dropping a ticket

`koi drop T-3 --reason "nobody needs it"` says that a ticket will not be done. Use it instead of `done`, which looks as if it was built, and instead of `pause`, which keeps it on the board. In a terminal koi asks for a missing reason; without one it fails.

- What works on the ticket stops first, as [above](#closing-or-pausing-a-ticket).
- The ticket leaves `koi ls` and `koi status`, moves to the Done column of the board with the tag `dropped` and its reason, and is not in release notes, done counts or the cost per ticket. Its file, log, runs and cost stay. Find it with `koi ls -s dropped`.
- Its branch becomes the tag `dropped/T-3` in your local repository, then koi deletes the branch, also on the remote when `git.push` is on. The tag is not pushed. `git branch NAME dropped/T-3` brings the work back.
- A split ticket: koi asks whether to drop its open parts too. Without a terminal say `--parts` or `--no-parts`. When every part was dropped, the parent is dropped as well; when some were done, it is done.
- Tickets that name it in `depends_on` or `ships_with` would wait forever, so they show in Needs you as `depends on dropped T-3`. Go on without it (`koi edit T-5 --without T-3`), undrop it, or drop that ticket too.
- An idea koi filed itself (`koi-autogenerated`) is not filed again after you dropped it.
- A ticket that is done or merged cannot be dropped.

`koi undrop T-3` puts it back in Ideas, where it starts fresh; a split ticket whose parts were not all dropped goes back to Split. It is the only way back: `retry`, `resume`, `pause`, `move`, `edit --status` and `done` refuse a dropped ticket and change nothing.

### Management commands

| Command | What it does |
|---|---|
| `koi project ls` · `new NAME --idea "…"` · `add PATH` | Projects. `new` creates a git repo under `projects_root`; `add` sets up an existing repo with short questions, without kAI (same flags as `koi init`). Both ask which AI tool the project uses; `--tool`, `--local-model`, `--local-url` and `--yes` work as for `koi init`. |
| `koi config` · `get\|set\|unset KEY [VALUE]` · `ls [-a] [--group G] [--place P]` · `edit [FILE]` · `path` | Show and change settings safely; `ls` lists what differs from the default (set by you or detected, or required and missing) grouped by [place](settings.md#the-six-places), with the number of hidden defaults; `-a` (every row, with when it applies), `--group` and `--place` show all their rows (an interactive menu without arguments; see [settings](settings.md)) |
| `koi workflow show [--yaml]` · `set --from FILE` · `edit` · `preset default\|design` `[--move-to STAGE]` `[--dry-run]` | The project's pipeline: print its stages and whether they are valid; edit it in `$EDITOR` (saved only when valid); or switch to a preset. Without an editor: `koi workflow show --yaml > wf.yaml`, change the file, `koi workflow set --from wf.yaml` (`-` = standard input). An invalid workflow or a role that does not exist changes nothing and exits 1 with the list of errors. A saved change prints the steps before and after; `set` and `preset` with `--dry-run` run the same checks and print the same, but save nothing. Removing a stage that has tickets needs `--move-to STAGE` (the tickets move, each with a log line; nothing is deleted); refused while the engine runs one of them. |
| `koi role ls` · `show NAME` · `set NAME --from FILE` · `edit NAME` · `diff NAME` · `reset NAME [--yes]` | Per-project role prompts: list built-in, override and custom roles, print the text in use (its source goes to stderr), replace it with a file (`-` = standard input; not empty, at most 200,000 characters), edit one in `$EDITOR` (copies the built-in first), show its diff, or reset it ([roles](roles.md)) |
| `koi rule ls` · `add NAME TEXT` · `edit NAME TEXT` · `rm NAME` | The project's house rules: every agent reads them, the reviewer sends back a change that breaks one ([house rules](roles.md#house-rules)) |
| `koi mcp ls\|add\|edit\|rm\|enable\|disable\|assign\|import` | The MCP servers agents may use ([settings](settings.md)) |
| `koi mcp test [NAME]` · `koi mcp status` | `test` probes NAME (or every enabled MCP server) without any AI call, records the result and prints one line each (`docs  ok  412ms  7 tools`, or `gh  down  auth: HTTP 401 (fix: check the token)`); exit 1 if one is down. `status` shows the stored results without probing. `koi mcp add/edit` probe the server afterwards (a failure only warns; `--no-test` skips). |
| `koi mcp usage [NAME] [--period today\|week\|month] [--json]` | MCP usage per server and tool (calls, error rate, average result tokens, estimated tokens and cost share) and hints for enabled-but-unused servers |
| `koi skill ls [--json]` · `add PATH\|ADDRESS [--force] [--yes]` · `rm NAME` · `assign ROLE NAME… [--clear]` | Skills a role's runs get: who gets each and how many runs opened it; add a local folder or one on GitHub, which koi shows before it asks. `--yes` copies without asking, for after you read what koi showed: it needs the GitHub address with the commit that koi printed ([skills](roles.md#skills)) |
| `koi job ls [--json]` · `show NAME` · `run NAME [--yes]` | Routines (free housekeeping without AI, and the [weekly architecture review](routines.md#weekly-architecture-review), which uses tokens) and [deploys](deploy.md) (`deploy-<env>`; `run` queues one, `--yes` skips the question for a release environment; failed ones are `DEPLOY` rows of `koi todo`: `show DEPLOY <env>`, `done DEPLOY <env>`; fetches of [data on another machine](data.md#seeing-and-repeating-a-fetch) are `data-<source>` in the same way, failed ones are `DATA F-<source>`; a failed update of the [agent tools](executors.md#tool-versions) is the row `TOOLS update`): `ls` shows each routine's name, state word (ok, off, failed, overdue, never ran, running), last and next run (from 100 columns also how long it took and what it is); `show` adds the schedule, why it is off, the last result or error and history; `run NAME` runs one now (exit 1 for an unknown or disabled job, while an agent is active, or when the job fails). `koi doctor` and the digest flag overdue, never-ran or failing ones. |
| `koi dash [--lan\|--no-lan\|--local\|--stop]` · `pair` · `devices` · `revoke ID\|--all` | The dashboard (also started by `koi up`) and phone access ([dashboard](dashboard.md)) |

### Reports (free, no AI)

| Command | What it does |
|---|---|
| `koi usage [--full]` | Your subscription windows as bars: used, time passed (the mark `\|` in the bar), pace (used minus passed), `ok` / `slow` / `stop`, and the reset time; a wide terminal also shows how many agents each window allows. `--full` adds Claude's own `/usage` text |
| `koi cost [today\|week\|month] [-a] [--overhead] [--json]` | Spend per role (with the brain's effect on tokens per run), the 10 most expensive tickets (`-a` for all), the 5 most expensive runs, the opus runs by cause (escalation, default, learned, fixed, other), merge conflicts by kind with their cost, an `MCP (estimated)` line, and average tokens per run with and without the brain. It also lists the damage per ticket and per model: reverts, later bugs, lines outside the plan, deleted tests, times sent back ([what counts](roles.md#damage-what-a-change-broke-besides-its-job)). `--overhead` prints the multi-agent overhead report instead: tokens, cache-read share and turns per ticket and stage, turns before the first edit, split against unsplit tickets, the merge verify minutes saved by reusing a koi check, and tickets that ran at the same time on shared files. It ends the ticket numbers with a [pipeline comparison](#compare-pipelines) and says [how often the planner asks](#how-often-the-planner-asks). |
| `koi models [--role R] [-a] [--json]` | The picks in short: model per role and size (`opus, not sonnet` when it differs from the configured model), thinking effort, why as a short word, success rate and judged runs (from 100 columns also a bar and the average cost), then suggested effort changes with their commands. `-a` shows every table with all rows: the picks with their full reason, then what `models.quality_bias` is expected to cost per week compared with `cost` (model before and after, cost per run and runs per week from the last 30 days; `~` = from runs of other sizes), then the learned scores (judged and total runs, success rate, damage in the good runs, average cost and tokens) and the damage per model; then success, sent-back runs, cost and tokens per thinking effort level with suggested changes; last, for the last 7 days, the newest escalated run per role with its reason and the opus runs by cause. The overhead report is `koi cost --overhead`. | |
| `koi digest [--mark]` | Digest in [short lines](glance-more.md#telegram): tickets merged since the last digest (default 24 h), unreleased count, cost, what needs you, when koi resumes, what runs first, and a week-usage forecast; `--mark` makes now the start of the next digest. koi also pushes it when it pauses for usage and daily after 08:00 local time. |

#### Compare pipelines

`koi cost --overhead` shows a table per pipeline: tickets, $/ticket, runs/ticket, bounces, docs bounces, replans (averages per ticket) and reverts (total).

- A ticket records its `pipeline` (the workflow name, `custom` for a stage list) at its first run and keeps it, also when that name no longer exists. Tickets without the label count as `unlabelled`.
- Only `done` tickets with a run in the period count, with the cost of all their runs. A split parent and its parts are one ticket, in the parent's pipeline.
- A revert is a commit on the work branch whose subject starts with `Revert "T-xxx` (what `git revert` writes). If the repo or branch cannot be read, reverts show `n/a`.

#### How often the planner asks

`koi cost --overhead` prints one line such as `Planner questions: asked on 2 of 40 plans (1 waited); re-plans per ticket 0.4 -> 0.2, bounces 0.9 -> 0.6` (`questions` in `--json`).

- The first part counts the planner runs in the period: how many had a question, and how many of those made the ticket wait for you.
- The averages compare tickets first planned before koi recorded planner questions with those planned since, over all time (`n/a` when there are none). Tickets still in progress count with what happened to them so far, so the second number can still rise.
- Only the `planner` role counts, not the `default` workflow's builder. Before the first such plan the line says `no plans yet`.

### System

| Command | What it does |
|---|---|
| `koi init [repo] [--yes] [--auto-merge] [--verify CMD] [--branch B] [--runner docker\|local] [--tool NAME] [--local-model MODEL] [--local-url URL]` | Set up koi for a repo, also an empty one: asks which AI tool it uses (`--tool` skips the question; `local-ai` needs a model, and `--local-model` or `--local-url` alone means `local-ai`), registers it with what koi detects, then opens [kAI](kai.md#setup-mode-koi-init) to set up the rest in a chat. When kAI cannot start it asks short questions, checks the setup, prints NEXT STEPS and lists detected data paths to confirm ([data](data.md)). `--yes`: no questions and no AI, accepts what koi detects, data paths included ([getting started](getting-started.md#koi-init)) |
| `koi release [--version X.Y.Z]` | Release the work branch now: version bump, changelog, `Release vX.Y.Z` commit, verify, fast-forward the release branch, tag, push ([merging](merging.md)) |
| `koi doctor [-a]` | Check the setup and say what to fix (problems first, each fix whole on its own line; passed checks are one line, `-a`/`--all` lists them): Docker, the agent image, the logins of your AI tools, MCP servers (a real probe), skills, routines, CI runtimes, runtime parity, every ticket file's header, the size of the [runs folder](storage.md#how-long-run-folders-stay). For each other tool the project, a stage or `fallback_tool` uses (e.g. codex) it checks that the binary is in the agent image (on PATH with the local runner) and the login is set (`OPENAI_API_KEY` or `codex login`; `COPILOT_GITHUB_TOKEN` for copilot; `GEMINI_API_KEY` for gemini, or its Google login file: run `gemini` once and choose Login with Google), and gives the exact fix. For `local-ai` it also checks the server ([Local AI](local-ai.md)) |
| `koi update [--version X.Y.Z]` | Update koi (installed by install.sh) ([getting started](getting-started.md#update)) |
| `koi system service install\|uninstall\|status` | Start koi at login via a systemd user unit (Linux) |
| `koi system image build [--tag T] [--no-browser] [--tools claude,codex,copilot,gemini]` | Build the agent image; without `--tools` it installs the tools in the variable `KOI_TOOLS`, the setting `new_project_tool` and the ones projects need (plus the image's current ones) |
| `koi system tool [NAME[,NAME...]]` | Choose the AI tool of new projects and show its login step; without a name it shows the saved choice or asks once ([getting started](getting-started.md#the-ai-tool-of-this-machine)) |
| `koi system brain maintain` | Brain upkeep without AI: split oversize notes into an index plus sub-notes, archive old Log/Decisions entries, correct the paths of moved files and add unlisted files in the map notes, refresh code outlines, list what needs a person |
| `koi system issues sync` | Push every ticket to the issue mirror now ([storage](storage.md)) |
| `koi system ci-check [--ref REF] [--python 3.12]` | Replay the repo's CI locally: clean clone, scrubbed env, one run per runtime version (exit 0 ok, 1 failed, 3 install failed, 4 runtime missing). koi runs it as the full check. |
| `koi system uninstall [--purge] [--dry-run]` | Remove koi ([getting started](getting-started.md#uninstall)) |

**Older names still work** and are hidden from help, so scripts keep working: `goal` and `new` (now `idea`,
`idea --ready`), `why` (`show`), `queue` (`ls --queue`), `done` and `move` (`edit --status`), `actions`
(`todo`; its `list`/`resolve`/`apply`), `jobs` and `skills` (`job`, `skill`), and `service`, `image`,
`brain`, `issues`, `ci-check`, `uninstall` (now under `system`).

A wrong or missing argument prints the usage line, koi's error, then what can be done: the choices of the argument with one line each (for example `koi system service` explains `install`, `uninstall` and `status`), or the command list for an unknown command (with a "maybe you meant" on Python 3.14+), and `More: koi <command> -h`. An unknown ticket also says how to list the ticket ids. Exit codes: 2 for usage errors, 1 for other errors.

### koi status and koi ls

The words, symbols and bars are those of [glance.md](glance.md). `koi status` shows, in this order:

- the state (`running`, `stopped`, `paused by you`, `paused: week pace until Tue 19:00`), busy agents of all projects (AI agents only, the same list as `NOW`), and how many items wait for you. A word after the agents says why fewer run, unless a usage bar says it; `1/2 1 check` = a check without AI uses the other slot; `koi ls --queue` has the numbers and the setting;
- problems, each with its command: broken ticket files, failed deploys, tool updates and data fetches, health alerts;
- usage bars, as in `koi usage`. With API billing: the money of today and this month against its caps. `usage ?` = koi has no reading yet;
- `NOW` what runs (work without AI by name: `full tests · no AI · 4 min`, short under 100 columns), `YOU` the first 3 items of `koi todo`, `NEXT` the first tickets in the queue, then one ticket per reason to wait. `! looping` or `! no output` after a running ticket: [its agent may be stuck](glance.md#words);
- `SPLIT` one line per split idea with work left, closest to finished first: `2 of 3 done`, and `! you: T-75` when a part waits for you (`! you: T-75 +1`: one more does);
- the open tickets by stage, and `RECENT`: runs that started, ended or failed, merges, releases, deploys, pauses and what needed you. Repeats are one line (`paused x3`).

With several projects (outside a project's folder) state, usage and the reason stand once at the top, then one block per project.

A ticket waits for one word (`usage`, `role limit`, `same files`, `merge queue`), a ticket id (`T-034`) or you (`! you`). `koi show T-3` and `koi why T-3` say more.

### Output

Like docker or kubectl, and the same for every command (T-383):

- In a pipe, on a terminal that is not UTF-8 or with `TERM=dumb`: plain ASCII, no icons, emoji, arrows, middle dots, ellipsis or typographic dashes. A UTF-8 terminal may show the symbols and bars of [glance.md](glance.md), always next to their word or number. Ticket titles and agent text are printed as written.
- Lists are tables: UPPERCASE headers, columns two spaces apart, numbers right-aligned, no trailing spaces. Lines fit the width of the terminal, or 120 columns in a pipe: a long title is cut with `...`, other long text continues on the next line. Ids and numbers are never cut.
- Single objects (`koi show --full`, `koi logs`, `koi job show`) are `Key: value` lines, then tables. `koi status` has its own layout ([glance.md](glance.md)).
- Times are local `YYYY-MM-DD HH:MM`; token counts and sizes are short (`1.2M`, `3.3MB`).
- Reports show the top 10 rows; `-a` shows all. Lists take `--json` for scripts.
- An empty result is a short note on stderr, so stdout stays empty for scripts.

`tests/test_cli_output.py` runs every read-only command and fails on a banned character or trailing spaces.

### Interactive mode

Run a command in a terminal **without** its required arguments and koi asks for them, with defaults in brackets:

- `koi idea`: project (if there are several and none is implied), title, details (end with an empty line), priority 1-5 (default 3), urgent? (= priority 1), then a summary to confirm. `--bug` creates the ticket with `kind: bug`; the default is `feature`.
- **Ticket kind:** every ticket has `kind: feature | bug | chore` in its front matter (missing or unknown values, as in older boards, read as `feature`). A human sets `bug` with `koi idea --bug`, the dashboard's "It is a bug" checkbox or its drawer's **Mark as bug** button (`POST /api/projects/{p}/tickets/{id}/kind`, body `{"kind": "bug"}`). The planner classifies each new ticket (`bug` only for fixes of existing misbehaviour) and stores it; a human's `bug` is never downgraded. Split parts without their own kind inherit the parent's kind.
- `koi show`, `why`, `retry`, `edit`: pick a ticket from a numbered list (`edit` without a flag then asks for the status; `retry` lists needs_human tickets first).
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

Messages koi sends by itself are one short line, the fact first, then the number: `✓ T-049 merged · $1.20`, `‖ paused · session 90% · until 22:40`. A second line says what to do. A question is always sent whole, with how to answer. When this koi has several projects, the line ends with the project (`✓ T-049 merged · shop`). `koi logs --events` keeps the whole sentence of every message; rare errors are still sent as that sentence. All kinds: [At a glance](glance-more.md#telegram).

| Command | What it does |
|---|---|
| `/status` | State, agents, usage, what runs, what waits (a count per reason), what needs you ([short lines](glance-more.md#status-and-usage)) |
| `/goal <text>` | Add an idea |
| `/show T-3` | One ticket with its latest handoff |
| `/retry T-3 [note]` · `/done T-3` | Send back to work, or close. `/done` refuses while the ticket has an open [approval gate](#approval-gates) |
| `/pause [T-3]` · `/resume [T-3]` | Pause or resume koi or one ticket ([pausing a ticket stops its agent](#closing-or-pausing-a-ticket)) |
| `/cost [today\|week\|month]` · `/usage` | Spend; usage, one line per window |
| `/digest` | The digest now (does not reset its period) |
| `/release [X.Y.Z]` | Release now (same as `koi release`) |
| `/stop` | Stop running agents and pause koi |
| `/help` | Command list |
