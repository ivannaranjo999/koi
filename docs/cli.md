# Commands

```sh
koi VERB THING [NAME]      # koi get tickets, koi describe ticket T-3, koi set config KEY VALUE
```

If you know `kubectl`, you know `koi`. `koi -h` shows everything on one screen, `koi VERB -h` lists the things of a verb, and `koi VERB THING -h` explains the options with examples. `koi` alone shows the status.

## Verbs and things

| Verb | What it does |
|---|---|
| `get` | lists things, or shows one in short |
| `describe` | everything about one thing |
| `create` | makes a new one |
| `set` | changes a value: `KEY=VALUE`, or the new text |
| `edit` | opens it in `$VISUAL` or `$EDITOR` and saves it only when valid |
| `delete` | removes one |
| `run` | starts one now |

This table comes from the code (`python3 -m koi.things --markdown`); a test keeps it in sync.

| Thing | `get` | `describe` | `create` | `set` | `edit` | `delete` | `run` | What it is |
| --- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | --- |
| `tickets`, `ticket`, `t` | yes | yes | yes | yes | yes | yes |  | Ideas and bugs the team works on |
| `runs`, `run` | yes |  |  |  |  |  |  | What agents did, one row per run |
| `todo` | yes | yes |  |  |  | yes |  | What waits for you: questions, approvals, actions |
| `usage` | yes |  |  |  |  |  |  | Your Claude usage, and how many agents it allows |
| `cost` | yes |  |  |  |  |  |  | What the team spent |
| `models`, `model` | yes |  |  |  |  |  |  | Which model koi picks per role, and why |
| `digest` | yes |  |  |  |  |  | yes | What happened and what comes next |
| `release`, `releases` | yes |  | yes |  |  |  |  | What waits for a release, and what was decided |
| `jobs`, `job` | yes | yes |  |  |  |  | yes | Routines, deploys and data fetches |
| `projects`, `project` | yes | yes | yes |  |  | yes |  | The projects koi works on |
| `config` | yes | yes |  | yes | yes |  |  | Settings: values, defaults and their origin |
| `workflow` | yes |  |  | yes | yes |  |  | The stages a ticket goes through |
| `roles`, `role` | yes | yes |  | yes | yes | yes |  | The prompts of the agents |
| `rules`, `rule` | yes |  | yes | yes | yes | yes |  | House rules every change must follow |
| `skills`, `skill` | yes | yes | yes |  |  | yes |  | Folders with a SKILL.md that agents get to read |
| `mcp` | yes | yes | yes | yes | yes | yes | yes | The MCP servers agents may use |
| `project-tools`, `project-tool` | yes | yes |  | yes |  | yes |  | Tools the agents' image should have |
| `devices`, `device` | yes |  | yes |  |  | yes |  | Phones and browsers paired with the dashboard |
| `tool`, `tools` | yes |  |  | yes |  |  |  | The AI tool of new projects, and how to log in |
| `image` |  |  |  |  |  |  | yes | The Docker image agents run in |
| `brain` |  |  |  |  |  |  | yes | Upkeep of the project's notes, without AI |
| `ci-check` |  |  |  |  |  |  | yes | The repository's CI, replayed on this machine |
| `service` | yes |  | yes |  |  | yes |  | Starting koi at login (Linux, systemd) |

- **A ticket id is enough for a ticket:** `koi get T-3` is `koi get ticket T-3`. `T-3`, `t3` and `3` are the same.
- **`get` is the short view, `describe` the same thing in full.** A thing has `describe` only if you can pick one from a list by name or id (a ticket, a run, a role); a report such as usage, cost or a release has `get` with options instead (`koi get release --decisions`).
- **`get` and `describe` only read.** They never change anything and never print a secret.
- **Checks come first.** A wrong value changes nothing. `--dry-run` shows what would be lost, where something would be.
- **Releases cannot be deleted;** koi says why. A project can: [delete a project](#delete-a-project).

## Delete a project

```sh
koi delete project demo --dry-run     # show what would go and what stays, change nothing
koi delete project demo               # asks, then takes the project out of koi
koi create project demo --restore     # bring it back
koi delete project demo --purge       # delete its data for good (also after a plain delete)
```

koi stops the project's agents, forgets the project and goes on with the others; a running `koi up` needs no restart. Before it asks, it lists the open tickets, the running agents and the tickets that are done but not released. Without a terminal, or as `koi --no-input delete project demo`, it needs `--yes`.

- **By default the data is kept** in `~/.koi/removed/<name>/<time>/`: settings, `.env` file, board, brain and run history. The agent image stays too. `--restore` brings back the newest kept copy.
- **`--purge` deletes for good:** that data and every kept copy, the project's `.env` file, its containers and its own agent image (never the shared `koi-agent` image). The daily [backups](storage.md) still hold settings, board and brain (and the `.env` file when `backup_secrets` is on) until they rotate out.
- **The repository is never touched:** no files, no branches, nothing pushed. A stopped agent's work that it had not handed over stays in its run folder.
- A repository that lies inside the project's data folders is refused; move it first. Of a link among those folders only the link goes.
- It works on your computer only; [kAI](kai.md) gives you the command to run.

## Commands beside the verbs

| Command | What it does |
|---|---|
| `koi status [-a]` | [koi at a glance](glance-more.md#koi-status): what runs, what needs you, what comes next and why it waits |
| `koi up [-d]`, `koi down` | start or stop koi for all projects, with the dashboard; stopping keeps the work |
| `koi idea "…" [--bug]` | give the team [an idea or a bug](tickets.md#give-koi-work); the same as `koi create ticket` |
| `koi approve T-3 [ITEM]` | say yes to [what waits for you](tickets.md#what-waits-for-you-koi-get-todo) |
| `koi answer T-3 "…"` | answer an agent, or say what to change |
| `koi pause [T-3]`, `koi resume [T-3]` | pause or go on: the project, or [one ticket](tickets.md#closing-or-pausing-a-ticket) |
| `koi set T-3 note="…"`, `koi set T-3 --from FILE` | [add a note or replace the text](tickets.md#the-text-of-a-ticket) of a ticket; `koi get T-3 --description` prints it, `koi edit ticket T-3` opens it |
| `koi retry T-3 [--note "…"]` | send [a ticket](tickets.md#change-a-ticket) back to work |
| `koi logs T-3`, `koi logs RUN` | [what an agent did](tickets.md#look-at-a-ticket); `--events`: what koi did |
| `koi chat` | talk to [kAI](kai.md), the assistant for using koi |
| `koi dash [--lan]` | the [dashboard](dashboard.md), also on your phone |
| `koi init [REPO]` | [set up koi](getting-started-init.md) for a repository |
| `koi doctor [-a]` | check the setup and say what to fix |
| `koi update`, `koi uninstall` | [update](getting-started-upkeep.md#update) koi, or [remove](getting-started-upkeep.md#uninstall) it |

`koi get cost` also shows, per role, how many tokens a run read from the brain notes and from code ([roles](roles.md#project-brain)).

More about one thing: [tickets](tickets.md), [settings](settings.md), [MCP servers](mcp.md), [workflow, cost and models](workflow.md), [roles, rules and skills](roles.md), [jobs](routines.md), [deploys](deploy.md), [releases and the CI check](merging.md), [the AI tool](getting-started.md#the-ai-tool-of-this-machine), [phones](dashboard.md#use-koi-from-your-phone).

## Options

- `-p NAME`: the project, before the verb or after it. Default: the one whose repository you are in.
- `-o json|yaml|id`: data for scripts, on every `get`. `id` prints only the names (a todo item: `T-3 A1`; a setting: its key). A report such as `cost` has no ids. One thing is an object, a list is a list. `describe job` and `describe mcp` take `json` and `yaml`.
- `-a`: all rows. `-y`: don't ask. `--no-input`: never ask questions, a missing argument is an error.

## Output

- In a pipe, on a terminal that is not UTF-8, or with `TERM=dumb`, koi prints plain ASCII. A UTF-8 terminal also shows the symbols and bars of [glance.md](glance.md).
- Lists are tables as wide as the terminal, or 120 columns in a pipe. Long titles are cut with `...`; ids and numbers never.
- Times are local. An empty result is a note on stderr, so stdout stays empty.
- Exit code 2: the command was wrong, and koi says what can be done instead. 1: any other error.

## Interactive mode

In a terminal koi asks for what is missing, with the default in brackets: `koi idea` for the project, title, details and priority; `koi retry`, `koi describe ticket` and `koi delete ticket` for a ticket from a list; `koi set ticket` also for the status; `koi logs` for a run; `koi create project` for an idea or a repository; `koi set config` opens a menu. Ctrl+C or Ctrl+D cancels (exit 130).

In a script, or with `--no-input`, koi never asks.
