# Commands

The `koi` command reference and interactive mode.

## Commands

Look at things with `koi VERB THING [NAME]`, like kubectl ([below](#verbs-and-things)). Next to it there are a few common
commands. `koi -h` lists
them grouped; `koi COMMAND -h` explains one. `koi` alone shows the status. Global flags work with every
command: `-p NAME` (the project; default: the one whose repo you are in), `--no-input` (never ask). Ticket
ids can be written `T-143`, `t143` or `143`.

A ticket id is `T-` and a plain number: `T-1`, `T-23`, `T-14233`. koi versions up to v0.13.5 filled small
numbers with zeros (`T-007`). Those tickets keep that id, because their branches, commits and runs carry it; new
tickets go on with plain numbers. Both are found by number: `7`, `T-7` and `T-007` mean the same ticket.

### Verbs and things

`koi get THING` lists things, `koi get THING NAME` shows one in short, `koi describe THING NAME` shows everything about it. `koi delete todo` takes an item off your list. What changes things:

| Thing | `create` | `set` | `edit` (in `$EDITOR`) | `delete` |
|---|---|---|---|---|
| `ticket` | a new idea or bug | `KEY=VALUE` | | drop it |
| `config` | | `KEY VALUE`, or `KEY --default` | a whole file | |
| `workflow` | | a preset, `--from FILE`, or one stage: `--stage ID tool=NAME mcp=A,B` | the stages | |
| `role` | | `--from FILE`, `--default`, or `skills=A,B` | its prompt | a custom role |
| `rule` | `NAME "TEXT"` | `NAME "TEXT"` | its text | yes |
| `project` | `NAME --idea "…"`, or `--repo PATH` | | | |
| `skill` | a folder or a GitHub address | | | one of your own |
| `mcp` | `NAME --command CMD` or `--url URL`, or `--import` | the same options, `enabled=true\|false` | its definition | yes |
| `release` | release now | | | |
| `device` | a pairing code | | | sign it out: `ID` or `--all` |
| `tool` | | `NAME[,NAME...]`, the AI tool of new projects | | |
| `service` | start koi at login | | | don't start it at login |

`koi run THING` starts something now:

| Thing | What runs |
|---|---|
| `job NAME` | a routine, a deploy (`deploy-ENV`) or a data fetch (`data-NAME`) |
| `mcp [NAME]` | the health check of the MCP servers |
| `digest` | prints the digest and starts the next one from now |
| `image` | builds the agent image |
| `brain` | upkeep of the project's notes, without AI |
| `ci-check` | the repository's CI, on this machine |

What can be read:

| Thing | Also | `get` | `describe` |
|---|---|---|---|
| `tickets` | `ticket`, `t` | yes | yes |
| `runs` | `run` | yes | `koi logs RUN` |
| `todo` | | [what waits for you](#what-koi-get-todo-lists) | one item: `koi describe todo T-3 A1` |
| `usage` | | your subscription windows | why koi runs fewer agents |
| `cost` | | what the team spent | what working with several agents costs on top |
| `models` | `model` | the model per role | |
| `digest` | | what happened, what comes next | |
| `release` | `releases` | what waits for a release | the release decisions |
| `jobs` | `job` | routines, deploys, data fetches | one with its history |
| `projects` | `project` | every project with its state | its facts and the summary agents read |
| `config` | | changed settings, or the value of one KEY | what a setting does, its default, value and origin |
| `workflow` | | the stages; `-o yaml` for `koi set workflow` | |
| `roles` | `role` | every role; with NAME its prompt | its source, who uses it, the difference from the built-in |
| `rules` | `rule` | the house rules | |
| `skills` | `skill` | who gets each skill, how often it was opened | one with its roles, runs and files |
| `mcp` | | the MCP servers with their last health result | definition, stages, health and usage |
| `devices` | `device` | phones and browsers paired with the dashboard | |
| `tool` | `tools` | the AI tool of new projects and its login step | |
| `service` | | whether koi starts at login and runs (`-o json\|yaml`) | |

- A ticket id alone means that ticket: `koi get T-3` and `koi get 3` are `koi get ticket T-3`.
- `koi get` alone lists the things it knows, and so does every other verb; `koi get tickets -h` explains the options.
- `koi get ... -o json|yaml|id` prints data for scripts, or only the ids (of a todo item: ticket and item, `T-3 A1`; of a job, project, role, rule, skill or server: its name; of a setting: its key; of the workflow: its stages; of the AI tool: its name). One ticket is one object, a list is a list. Reports (`usage`, `cost`, `models`, `digest`, `release`) have no ids: `-o json|yaml`. `describe cost` and `describe job` take `-o json|yaml` too.
- `-p NAME` may also stand after the verb: `koi get tickets -p shop`.
- `get` and `describe` only read: they never change anything and never print a secret.
- `koi delete skill|mcp|device --dry-run` runs every check and says what would go. Projects and releases cannot be deleted; koi says why.

### Common commands

| Command | What it does |
|---|---|
| `koi` · `koi status [-a]` | [koi at a glance](#koi-status-and-koi-get-tickets): state, busy agents, what needs you, problems with their fix, usage bars, what runs, what comes next and why it waits, how far each split idea is, the latest events (`-a` lists every open ticket instead of the first ones) |
| `koi up [-d]` · `koi down` | Start or stop koi for **all** projects (`-p NAME` for one) plus the dashboard. `koi down` also stops [kAI](kai.md). Stopping keeps the work. |
| `koi chat` | Talk to [kAI](kai.md), the assistant for using koi, in this terminal. Starts its container when needed (Docker and your Claude login). Ctrl-b, then d leaves without stopping it. Inside that container, commands that need this machine (`up`, `init`, `create project`, …) refuse and print what to run here ([list](kai.md#koi-commands-inside-the-container)). |
| `koi idea "…" [--bug] [-P 1-5] [--details "…"]` · `koi create ticket "…"` (the same) | Give a project an idea; the builder takes it from there. `--bug` marks a bug (released on its own as a hotfix). `--ready [--role R]` says the ticket is already planned: it is built and never split; `--depends T-1,T-2`, `--details-file FILE`, `--hotfix` (hotfix lane: branch from the release branch) set exact fields. |
| `koi get tickets [-a] [-s STATUS] [-P N] [--bug] [--parent ID] [-o FORMAT]` | Tickets as a table (ID, priority, stage, NOW, title; from 100 columns on also kind and cost). NOW is [one short word](#koi-status-and-koi-get-tickets) or the ticket it waits for. Open tickets only, the ones closest to done first; `-a` adds done and dropped ones, `-s dropped` lists only the dropped ones. Filters combine; `-s` and `-P` take several values (`-s testing,review`; status names as in `-o json`). `-o id` prints only the ids (for scripts), `-o json` or `-o yaml` every field, with the whole sentence in `note` (`waits: Same-file cap`, `waits for your answer since 2026-12-23 10:00`). `--queue` prints the grouped queue view instead (running now, the merge queue with each ticket's position, stage and what it waits for, next up, waiting by reason; with `-o json` the raw snapshot; see [queue](queue.md)). |
| `koi get T-3` | A short card, at most 12 lines: title, the stages of the project's workflow with the current one marked, why the ticket waits (one short word, or the ticket it waits for), cost and runs, and the next step: a command when it needs you, else when it goes on by itself. `proof  missing` or `broken` appears only when the proof of the last coding round is not there. The look: [glance.md](glance.md#koi-get-t-3). |
| `koi describe T-3 [-n N]` | First why it waits, in full: the sentence from the last [queue](queue.md) snapshot, when it ends, the setting that changes it with its value (usage waits also show the usage bars), or what you are asked and the command for it. Then everything about the ticket: its file, files shared with tickets in flight, the latest handoff, the latest N decisions (default 10) in plain words with merge timing and resolver cost, and its runs with the model reason. **TIME** lists the steps in order (each run, with `try 2` when the role ran before, each merge, and `waiting` where nothing ran for a minute or more between two steps) with start, duration, outcome and cost, then the sums: `working` counts steps that overlap once, a running step counts up to now, and `-` means the time was not stored. koi does not store why a past wait happened, so it does not say. It ends with a **Proof** section: for the newest 3 runs that left proof, `run <id> <role> <time>`, then each file (text files as their first 20 lines, images as the full path to open), and `No proof: <reason>` when the latest coding round gave a reason instead; `Proof: none yet` when there is neither. `-n N` alone also prints everything. |
| `koi describe usage` · `koi describe release [-n N]` | How many agents koi runs now and why, the usage windows and every setting that changes it (one line when koi is stopped); the release decisions with their exact input |
| `koi get release [-n N]` | What waits for a release, the last release and the latest release decisions |
| `koi logs T-3` · `koi logs RUN` | What an agent did, in plain sentences: its own words, below them its steps and what it thought before them (`Thinking: ...`, one shortened line each; `!` marks what went wrong, with the reason), and a header with the phase, time, cost and model. Works while the run goes on, and until koi deletes the run's folder (`runs.keep_days`). Without an argument, in a terminal: pick one of the recent runs |
| `koi logs RUN --full` | The same with every thought in full. Claude gives a summary of its thinking, not the thinking word for word; runs started before koi asked for it (T-394) have no thoughts to show |
| `koi logs RUN --raw` | The same run with every tool call as the agent sent it (`think` lines are shortened; `--raw --full` prints them whole) |
| `koi get runs [T-3] [-n N]` | Recent runs (number, ticket, role, status, cost, start), newest first; default 15. `-o json` has also the model, the turns and the end |
| `koi logs --events [T-3] [-n N]` | Every event koi recorded (time, ticket, kind, whole text), also the internal ones `koi status` leaves out; newest last, default 15. A pacing or budget message that only changes its numbers, and the summary of skipped ideas, come at most once an hour |
| `koi set T-3 [priority=N] [kind=bug\|feature\|chore] [title="…"] [without=T-1] [status=S]` | Change a ticket (in full: `koi set ticket T-3 …`), like the dashboard's ticket actions. Every pair is checked first: one wrong pair changes nothing. The priority changes only while the ticket is backlog or planned. `status=done` closes it, `status=backlog` also puts a dropped ticket back; any other status moves it (a workflow's own stage ids work too). Closing it [stops its agent](#closing-or-pausing-a-ticket). `without=T-1` takes T-1 out of what the ticket waits for and merges with. |
| `koi retry T-3 [--to STAGE] [--note "…"]` | Send a ticket back to work, usually after Needs you. `--note` adds something for the agent; to a question, answer with `koi answer`. |
| `koi pause [T-3]` · `koi resume [T-3] [--force]` | Pause or resume a project, or one ticket. Pausing a project starts no new runs and lets the running ones finish; pausing a ticket [stops its agent](#closing-or-pausing-a-ticket). `--force` also ends a usage or budget pause: koi then checks the real Claude usage and pauses again only when it is still too high. |
| `koi delete T-3 [-r "…"] [--parts\|--no-parts] [--dry-run]` · `koi set T-3 status=backlog` | Say that a ticket [will not be done](#dropping-a-ticket) (`--dry-run` only shows what would be dropped), or put it back in Ideas. |
| `koi get todo [-v] [-o FORMAT]` · `koi describe todo T-3 A1` · `koi approve T-3 [A1] [-y]` · `koi delete todo T-3 A1` | Needs you: [everything that waits for you](#what-koi-get-todo-lists). For what an agent asked a person to do (`A1`), `approve` marks one done; when it asks for a setting, koi shows it, asks, writes it and then marks it done. `delete todo` only takes it off the list and writes nothing: use it when you changed the setting yourself. Without an item id `approve` works only when exactly one thing on the ticket waits; otherwise it lists them and changes nothing. `koi describe todo T-3 A1` prints one item in full. Rows of the pseudo ticket `DATA` are data paths for agents ([data](data.md#choosing-later-koi-get-todo)): `koi describe todo DATA A1` lists them numbered, `koi approve DATA A1 [--only 1,3]` allows them, `koi delete todo DATA A1` skips them for good. Rows of `RULES` are house rules agents propose: `koi approve RULES NAME [-y]` accepts one, `koi delete todo RULES NAME` dismisses it for good ([house rules](roles.md#house-rules)). |
| `koi describe todo T-3 G1` · `koi approve T-3 [G1]` · `koi answer T-3 "…"` | An [approval gate](workflow.md#approval-gates): look at it, say OK, or send it back with what to change. `koi answer` also answers an agent's question. See [approval gates](#approval-gates). |

#### What koi get todo lists

One table per kind. What holds other work comes first, then what holds only its own ticket, then what blocks nothing. The BLOCKS column says which:

- `T-166, parent T-145`: open tickets that cannot finish before this one, directly or through another ticket (`depends_on`, `ships_with`), and split ideas that stay open;
- `the next release`: koi's last release check waits for this ticket or for one behind it. Never said with `git.release: manual`, where you decide;
- `this ticket`: only the ticket itself waits;
- `nothing`: no work waits for it. `-v` says why, for example *koi goes on with the default*.

The kinds:


- approval gates (`G1`), see [below](#approval-gates);
- held tickets: every ticket in Needs you (`needs_human`), with the reason and the command that lets it go on;
- tickets that depend on a [dropped](#dropping-a-ticket) one, with the command that lets them go on without it;
- actions for a person (`A1`), and the rows `DEPLOY` (a failed deploy), `TOOLS` (a failed update of the agent tools), `DATA` (data for agents), `TESTS` ([tests on GitHub](merging.md#tests-on-github) that keep failing) and `RULES` (a [house rule](roles.md#house-rules) an agent proposes).

The command for a held ticket depends on the reason. It is `koi answer T-3 "your answer"` when an agent asked something and `koi retry T-3` after a failure (`koi answer T-3 "…"` retries with a note). When a retry alone would stop at the same point, the command also removes the cause, for example `koi set config billing.per_ticket_usd 13 && koi retry T-3` for a used-up ticket budget. A ticket held only by its own blocking action shows as that `A1`, not twice. Answered, closed and paused tickets leave the list; a done ticket keeps its open actions, and a paused one its approval gate.

`-v` prints each item in full, with one line on what to do. `-o json` prints one list of `{kind, ticket, id, title, text, command, waits, blocks, blocks_tickets, blocks_release, todo, since, why, how}`; `kind` is `gate`, `hold`, `dropped`, `action`, `deploy`, `tools`, `data`, `fetch`, `tests` or `rule`, and `waits` says whether work is held, `blocks` is the sentence above and `todo` what to do.

`koi status`, `koi get digest` and the dashboard's Needs you show the same items with the same count. `koi status` says it in short in its YOU rows (`blocks T-166 +1`, `blocks release +1`, `blocks itself`, `blocks nothing`); failed deploys, data fetches, tool updates and tests on GitHub stand there as problems and block nothing. The digest lists the first three, then how many more there are.

#### Approval gates

A ticket in an approve stage waits for your OK. `koi get todo` lists these gates first: ticket, gate id, since when, branch and title. `-v` and `koi describe todo T-3 G1` print what changed since your last OK (when koi asks again), the checklist, the branch and the paths of the latest screenshots.

- `koi approve T-3 G1` says OK; `koi approve T-3` does too when nothing else on the ticket waits.
- `koi answer T-3 "make the title smaller"` sends the ticket back to the agent with the text. Without text it asks in a terminal, and otherwise fails with `missing answer`.

A ticket without an open gate, a gate already decided or an older gate id changes nothing (exit 1). `koi set T-3 status=done` refuses while a gate is open. See [approval gates](workflow.md#approval-gates).

### Closing or pausing a ticket

When you close a ticket (`koi set T-3 status=done`), pause it (`koi pause T-3`) or move it to
another status koi does not work on (e.g. `needs_human`), the running koi stops what works on that ticket within a
tick or two: its agent (any AI tool, any runner), its command stage and its merge tests. The same
holds for the dashboard and kAI. The answer says so when something was running.

- The work so far is committed to the ticket's branch, its cost is recorded, and no failed attempt counts.
- The run's outcome, the ticket's log and the notification say why: `stopped: the ticket was closed`.
- `koi resume T-3` goes on from the saved branch. When you resume before koi stopped the agent, that run simply goes on
  and the ticket returns to where it was: Building when it is being built. A closed ticket does not start again by itself.
- A run that ends by itself at that moment keeps its result, but no next stage starts.
- Only your decision stops a run, never a status koi sets itself. When koi is not running, only the status changes.

### Dropping a ticket

`koi delete T-3 --reason "nobody needs it"` says that a ticket will not be done. Use it instead of `koi set T-3 status=done`, which looks as if it was built, and instead of `pause`, which keeps it on the board. In a terminal koi asks for a missing reason; without one it fails. `--dry-run` shows what would be dropped, with its parts and who depends on it, and changes nothing.

- What works on the ticket stops first, as [above](#closing-or-pausing-a-ticket).
- The ticket leaves `koi get tickets` and `koi status`, moves to the Done column of the board with the tag `dropped` and its reason, and is not in release notes, done counts or the cost per ticket. Its file, log, runs and cost stay. Find it with `koi get tickets -s dropped`.
- Its branch becomes the tag `dropped/T-3` in your local repository, then koi deletes the branch, also on the remote when `git.push` is on. The tag is not pushed. `git branch NAME dropped/T-3` brings the work back.
- A split ticket: koi asks whether to drop its open parts too. Without a terminal say `--parts` or `--no-parts`. When every part was dropped, the parent is dropped as well; when some were done, it is done.
- Tickets that name it in `depends_on` or `ships_with` would wait forever, so they show in Needs you as `depends on dropped T-3`. Go on without it (`koi set T-5 without=T-3`), put it back, or drop that ticket too.
- An idea koi filed itself (`koi-autogenerated`) is not filed again after you dropped it.
- A ticket that is done or merged cannot be dropped.

`koi set T-3 status=backlog` puts it back in Ideas, where it starts fresh; a split ticket whose parts were not all dropped goes back to Split. It is the only way back: `retry`, `resume`, `pause` and every other `koi set` refuse a dropped ticket and change nothing.

### Management commands

| Command | What it does |
|---|---|
| `koi get projects` · `koi describe project [NAME]` | Every project with its state, billing and who merges; the facts of one project, then the summary agents read |
| `koi create project NAME [--idea "…"] [--no-auto-merge]` · `koi create project [NAME] --repo PATH [--auto-merge] [--verify CMD] [--runner docker\|local] [--branch B]` | A new git repo under `projects_root` for an idea, or an existing repo with short questions, without kAI. Both ask which AI tool the project uses; `--tool`, `--local-model`, `--local-url` and `--yes` work as for `koi init`. An option of the other kind is an error |
| `koi get config [-a] [--group G] [--place P]` · `koi get config KEY [--show-origin] [--global]` · `koi get config --path` · `koi describe config KEY` | What differs from the default (set by you or detected, or required and missing) grouped by [place](settings.md#the-six-places), with the number of hidden defaults; `-a` (every row, with when it applies), `--group` and `--place` show all their rows. With KEY its value; `--path`: where the files are. `describe`: what a setting does, its default, its value and where that comes from. Secrets only show whether they are set, also with `-o` |
| `koi set config KEY [VALUE] [--stdin] [--global]` · `koi set config KEY --default` · `koi edit config [FILE]` | Change a setting safely, put it back to its default, or open a whole file in `$EDITOR`. `koi set config` alone opens a menu in a terminal ([settings](settings.md)) |
| `koi get workflow [-o yaml]` | The project's pipeline: its stages and whether they are valid; `-o yaml`: the full text, ready for `koi set workflow --from -` (the same steps again change nothing: a preset stays a preset) |
| `koi set workflow default\|design` · `koi set workflow --from FILE` · `koi edit workflow` (all with `[--move-to STAGE]`, `set` also with `[--dry-run]`) | Switch to a preset, replace the pipeline with a file, or edit it in `$EDITOR` (saved only when valid). Without an editor: `koi get workflow -o yaml > wf.yaml`, change the file, `koi set workflow --from wf.yaml` (`-` = standard input). An invalid workflow or a role that does not exist changes nothing and exits 1 with the list of errors. A saved change prints the steps before and after; `--dry-run` runs the same checks and prints the same, but saves nothing. Removing a stage that has tickets needs `--move-to STAGE` (the tickets move, each with a log line; nothing is deleted); refused while the engine runs one of them. |
| `koi set workflow --stage ID [tool=NAME] [mcp=A,B] [--approve] [--dry-run]` | Change one stage: its agent tool (`tool=default`: the project's) and the MCP servers it may use (the whole list; `mcp=` clears it). A server that writes outside the repository needs a person's yes for each stage: koi asks, or `--approve`. A preset is written out as its list of stages, and comments inside the workflow block are lost |
| `koi get roles` · `koi get role NAME` · `koi describe role NAME` | Built-in, override and custom roles; the prompt in use (its source goes to stderr); where it comes from, the stages that use it and how it differs from the built-in ([roles](roles.md)) |
| `koi set role NAME --from FILE` · `koi edit role NAME` · `koi set role NAME --default` · `koi delete role NAME [-y]` | Per-project role prompts: replace one with a file (`-` = standard input; not empty, at most 200,000 characters), edit it in `$EDITOR` (copies the built-in first), go back to the built-in, or delete a custom role |
| `koi set role ROLE skills=A,B [-p NAME]` | The skills a role's runs get (the whole list; `skills=` removes it): machine-wide, or with `-p NAME` for one project. koi says where it saved it ([skills](roles.md#skills)) |
| `koi get rules` · `koi create rule NAME "TEXT"` · `koi set rule NAME "TEXT"` · `koi edit rule NAME` · `koi delete rule NAME` | The project's house rules: every agent reads them, the reviewer sends back a change that breaks one ([house rules](roles.md#house-rules)) |
| `koi get mcp [NAME]` | The MCP servers agents may use: where each is defined, its last health result (no probing), its stages, and whether its secrets are set ([settings](settings.md)). `-p NAME` or a project's repo: its servers and the machine-wide ones; elsewhere only the machine-wide ones |
| `koi describe mcp [NAME] [--period today\|week\|month] [-o json\|yaml]` | Definition, stages, health with its fix, and usage per server and tool (calls, error rate, average result tokens, estimated tokens and cost share), with hints for enabled-but-unused servers |
| `koi create mcp NAME …` · `koi set mcp NAME …` · `koi set mcp NAME enabled=true\|false` · `koi edit mcp NAME` · `koi delete mcp NAME [--dry-run]` · `koi create mcp --import [NAME …]` | Define, change, switch on or off, or delete an MCP server, or copy servers from your own configs ([settings](settings.md)). `koi edit mcp` opens the definition as YAML and saves it only when valid; values of `env` and `headers`, and what looks like a secret, show as `***` and stay as they are unless you write a new value |
| `koi run mcp [NAME]` | Probes NAME (or every enabled MCP server) without any AI call, records the result and prints one line each (`docs  ok  412ms  7 tools`, or `gh  down  auth: HTTP 401 (fix: check the token)`); exit 1 if one is down. `koi create mcp`, `koi set mcp` and `koi edit mcp` probe the server afterwards (a failure only warns; `--no-test` skips). |
| `koi get skills [NAME]` · `koi describe skill NAME` | Skills a role's runs get: who gets each and how many runs opened it, with koi's built-in design guide; one skill with its roles, runs and files |
| `koi create skill PATH\|ADDRESS [--force] [--yes]` · `koi delete skill NAME [--dry-run]` | Add a local folder or one on GitHub, which koi shows before it asks. `--yes` copies without asking, for after you read what koi showed: it needs the GitHub address with the commit that koi printed ([skills](roles.md#skills)) |
| `koi get jobs [NAME] [-o FORMAT]` · `koi describe job NAME [-o json\|yaml]` · `koi run job NAME [--yes]` | Routines (free housekeeping without AI, and the [weekly architecture review](routines.md#weekly-architecture-review), which uses tokens) and [deploys](deploy.md) (`deploy-<env>`; `run` queues one, `--yes` skips the question for a release environment; failed ones are `DEPLOY` rows of `koi get todo`: `koi describe todo DEPLOY <env>`, `koi delete todo DEPLOY <env>`; fetches of [data on another machine](data.md#seeing-and-repeating-a-fetch) are `data-<source>` in the same way, failed ones are `DATA F-<source>`; a failed update of the [agent tools](executors.md#tool-versions) is the row `TOOLS update`): `get` shows each routine's name, state word (ok, off, failed, overdue, never ran, running), last and next run (from 100 columns also how long it took and what it is); `describe` adds the schedule, why it is off, the last result or error and history; `run NAME` runs one now (exit 1 for an unknown or disabled job, while an agent is active, or when the job fails). `koi doctor` and the digest flag overdue, never-ran or failing ones. |
| `koi dash [--lan\|--no-lan\|--local\|--stop]` · `koi create device` · `koi get devices` · `koi delete device ID\|--all [--dry-run]` | The dashboard (also started by `koi up`) and phone access ([dashboard](dashboard.md)) |

### Reports (free, no AI)

| Command | What it does |
|---|---|
| `koi get usage [--full] [-o json\|yaml]` | Your subscription windows as bars: used, even pace (the mark `\|` in the bar and the column `TARGET`: the share of the window passed × your stop line), pace (used minus even pace), `ok` / `slow` / `stop`, and the reset time; a wide terminal also shows how many agents each window allows. `--full` adds Claude's own `/usage` text |
| `koi get cost [today\|week\|month] [-a] [-o json\|yaml]` | Spend per role (with the brain's effect on tokens per run), the 10 most expensive tickets (`-a` for all), the 5 most expensive runs, the opus runs by cause (escalation, default, learned, fixed, other), merge conflicts by kind with their cost, an `MCP (estimated)` line, and average tokens per run with and without the brain. It also lists the damage per ticket and per model: reverts, later bugs, lines outside the plan, deleted tests, times sent back ([what counts](roles.md#damage-what-a-change-broke-besides-its-job)). |
| `koi describe cost [today\|week\|month] [-a] [-o json\|yaml]` | The multi-agent overhead report: tokens, cache-read share and turns per ticket and stage, turns before the first edit, split against unsplit tickets, the merge verify minutes saved by reusing a koi check, and tickets that ran at the same time on shared files. It ends the ticket numbers with a [pipeline comparison](#compare-pipelines). |
| `koi get models [ROLE] [-a] [-o json\|yaml]` | The picks in short: model per role and size (`opus, not sonnet` when it differs from the configured model), thinking effort, why as a short word, success rate and judged runs (from 100 columns also a bar and the average cost), then suggested effort changes with their commands. `-a` shows every table with all rows: the picks with their full reason, then what `models.quality_bias` is expected to cost per week compared with `cost` (model before and after, cost per run and runs per week from the last 30 days; `~` = from runs of other sizes), then the learned scores (judged and total runs, success rate, damage in the good runs, average cost and tokens) and the damage per model; then success, sent-back runs, cost and tokens per thinking effort level with suggested changes; then, per agent tool, medium builds by the model that started them, the medium against the strongest tier, with the cost of the whole ticket (repeat runs, reviews, reverts and the bugs it caused later; only free choices on normal risk, since koi first tried the medium tier on such a build, else the last 30 days). Its result is one sentence, also in the short view once both models have `models.learning.min_samples` merged tickets; when the medium tier is cheaper it names the command to use it, koi never switches by itself. With `-o json` it is `builds` (left out for a ROLE other than `builder`); last, for the last 7 days, the newest escalated run per role with its reason and the opus runs by cause. The overhead report is `koi describe cost`. | |
| `koi get digest [-o json\|yaml]` · `koi run digest` | Digest in [short lines](glance-more.md): tickets merged since the last digest (default 24 h), unreleased count, cost, what needs you, when koi resumes, what runs first, and a week-usage forecast; `get` changes nothing, `run` prints the same and makes now the start of the next digest. koi also records it when it pauses for usage and daily after 08:00 local time. |

#### Compare pipelines

`koi describe cost` shows a table per pipeline: tickets, $/ticket, runs/ticket, bounces, docs bounces, replans (averages per ticket) and reverts (total).

- A ticket records its `pipeline` (the workflow name, `custom` for a stage list) at its first run and keeps it, also when that name no longer exists. Tickets without the label count as `unlabelled`.
- Only `done` tickets with a run in the period count, with the cost of all their runs. A split parent and its parts are one ticket, in the parent's pipeline.
- A revert is a commit on the work branch whose subject starts with `Revert "T-xxx` (what `git revert` writes). If the repo or branch cannot be read, reverts show `n/a`.

### System

| Command | What it does |
|---|---|
| `koi init [repo] [--yes] [--auto-merge] [--verify CMD] [--branch B] [--runner docker\|local] [--tool NAME] [--local-model MODEL] [--local-url URL]` | Set up koi for a repo, also an empty one: asks which AI tool it uses (`--tool` skips the question; `local-ai` needs a model, and `--local-model` or `--local-url` alone means `local-ai`), registers it with what koi detects, then opens [kAI](kai.md#setup-mode-koi-init) to set up the rest in a chat. When kAI cannot start it asks short questions, checks the setup, prints NEXT STEPS and lists detected data paths to confirm ([data](data.md)). `--yes`: no questions and no AI, accepts what koi detects, data paths included ([getting started](getting-started.md#koi-init)) |
| `koi create release [--version X.Y.Z]` | Release the work branch now: version bump, changelog, `Release vX.Y.Z` commit, verify, fast-forward the release branch, tag, push ([merging](merging.md)) |
| `koi doctor [-a]` | Check the setup and say what to fix (problems first, each fix whole on its own line; passed checks are one line, `-a`/`--all` lists them): Docker, the agent image, the logins of your AI tools, MCP servers (a real probe), skills, routines, CI runtimes, runtime parity, every ticket file's header, the last [test results on GitHub](merging.md#tests-on-github), the size of the [runs folder](storage.md#how-long-run-folders-stay). For each other tool the project, a stage or `fallback_tool` uses (e.g. codex) it checks that the binary is in the agent image (on PATH with the local runner) and the login is set (`OPENAI_API_KEY` or `codex login`; `COPILOT_GITHUB_TOKEN` for copilot; `GEMINI_API_KEY` for gemini, or its Google login file: run `gemini` once and choose Login with Google), and gives the exact fix. For `local-ai` it also checks the server ([Local AI](local-ai.md)) |
| `koi update [--version X.Y.Z]` | Update koi (installed by install.sh) ([getting started](getting-started.md#update)) |
| `koi create service [--no-start]` · `koi get service [-o json\|yaml]` · `koi delete service` | Start koi at login via a systemd user unit (Linux); whether it is installed and runs (exit 1 when not); remove it |
| `koi run image [--tag T] [--no-browser] [--tools claude,codex,copilot,gemini]` | Build the agent image; without `--tools` it installs the tools in the variable `KOI_TOOLS`, the setting `new_project_tool` and the ones projects need (plus the image's current ones) |
| `koi set tool [NAME[,NAME...]]` · `koi get tool [-o FORMAT]` | Choose the AI tool of new projects and show its login step; `set` without a name shows the saved choice or asks once, `get` only shows ([getting started](getting-started.md#the-ai-tool-of-this-machine)) |
| `koi run brain` | Brain upkeep without AI: split oversize notes into an index plus sub-notes, archive old Log/Decisions entries, correct the paths of moved files and add unlisted files in the map notes, refresh code outlines, list what needs a person |
| `koi run ci-check [--ref REF] [--python 3.12]` | Replay the repo's CI locally: clean clone, scrubbed env, one run per runtime version (exit 0 ok, 1 failed, 3 install failed, 4 runtime missing). |
| `koi uninstall [--purge] [--dry-run]` | Remove koi ([getting started](getting-started.md#uninstall)) |

A wrong or missing argument prints the usage line, koi's error, then what can be done: the choices of the argument with one line each (for example `koi get cost year` explains `today`, `week` and `month`), or the command list for an unknown command (with a "maybe you meant" on Python 3.14+), and `More: koi <command> -h`. An unknown ticket also says how to list the ticket ids. Exit codes: 2 for usage errors, 1 for other errors.

### koi status and koi get tickets

The words, symbols and bars are those of [glance.md](glance.md). `koi status` shows, in this order:

- the state (`running`, `stopped`, `paused by you`, `paused: week pace until Tue 19:00`), busy agents of all projects (AI agents only, the same list as `NOW`), and how many items wait for you. A word after the agents says why fewer run, unless a usage bar says it; `1/2 1 check` = a check without AI uses the other slot; `koi get tickets --queue` has the numbers and the setting;
- problems, each with its command: broken ticket files, failed deploys, tool updates and data fetches, failing tests on GitHub, health alerts;
- usage bars, as in `koi get usage`. With API billing: the money of today and this month against its caps. `usage ?` = koi has no reading yet;
- `NOW` what runs (work without AI by name: `merge tests · no AI · 4 min`, short under 100 columns), `YOU` the first 3 items of `koi get todo`, `NEXT` the first tickets in the queue, then one ticket per reason to wait. `! looping` or `! no output` after a running ticket: [its agent may be stuck](glance.md#words);
- `SPLIT` one line per split idea with work left, closest to finished first: `2 of 3 done`, and `! you: T-75` when a part waits for you (`! you: T-75 +1`: one more does);
- the open tickets by stage, and `RECENT`: runs that started, ended or failed, merges, releases, deploys, pauses and what needed you. Repeats are one line (`paused x3`).

With several projects (outside a project's folder) state, usage and the reason stand once at the top, then one block per project.

A ticket waits for one word (`usage`, `role limit`, `same files`, `merge queue`), a ticket id (`T-034`) or you (`! you`). `koi get T-3` and `koi describe T-3` say more.

### Output

Like docker or kubectl, and the same for every command (T-383):

- In a pipe, on a terminal that is not UTF-8 or with `TERM=dumb`: plain ASCII, no icons, emoji, arrows, middle dots, ellipsis or typographic dashes. A UTF-8 terminal may show the symbols and bars of [glance.md](glance.md), always next to their word or number. Ticket titles and agent text are printed as written.
- Lists are tables: UPPERCASE headers, columns two spaces apart, numbers right-aligned, no trailing spaces. Lines fit the width of the terminal, or 120 columns in a pipe: a long title is cut with `...`, other long text continues on the next line. Ids and numbers are never cut.
- Single objects (`koi describe T-3`, `koi logs`, `koi describe job`) are `Key: value` lines, then tables. `koi status` has its own layout ([glance.md](glance.md)).
- Times are local `YYYY-MM-DD HH:MM`; token counts and sizes are short (`1.2M`, `3.3MB`).
- Reports show the top 10 rows; `-a` shows all. For scripts, `koi get` takes `-o json|yaml|id`; other lists and reports take `--json` where the tables above show it.
- An empty result is a short note on stderr, so stdout stays empty for scripts.

`tests/test_cli_output.py` runs every read-only command and fails on a banned character or trailing spaces.

### Interactive mode

Run a command in a terminal **without** its required arguments and koi asks for them, with defaults in brackets:

- `koi idea`: project (if there are several and none is implied), title, details (end with an empty line), priority 1-5 (default 3), then a summary to confirm. `--bug` creates the ticket with `kind: bug`; the default is `feature`.
- **Ticket kind:** every ticket has `kind: feature | bug | chore` in its front matter (missing or unknown values, as in older boards, read as `feature`). A human sets `bug` with `koi idea --bug`, the dashboard's "It is a bug" checkbox or its drawer's **Mark as bug** button (`POST /api/projects/{p}/tickets/{id}/kind`, body `{"kind": "bug"}`). The builder classifies each new ticket (`bug` only for fixes of existing misbehaviour) and stores it; a human's `bug` is never downgraded. Split parts without their own kind inherit the parent's kind.
- `koi describe ticket`, `koi retry`, `koi set ticket`, `koi delete ticket`: pick a ticket from a numbered list (`set ticket` without a pair then asks for the status; `retry` lists needs_human tickets first).
- `koi logs`: pick one of the recent runs.
- `koi create project`: first whether it is a new idea or a repository you already have. A new idea: name and first idea. A repository: its path (default: the current folder if it is a git repo), then the short questions. In a script name it: `koi create project --repo . --yes`.

With all arguments given nothing is asked and the output is unchanged. When stdin is not a terminal (scripts, pipes, CI) or you pass the global `--no-input` flag (`koi --no-input retry`), koi never asks and a missing argument is the usual usage error (exit 2). Ctrl+C or Ctrl+D cancels with exit 130.

