# kAI

kAI is the assistant for using koi: Claude Code in a terminal that knows what koi is. koi does not build
its own chat: history, `/resume`, `/model` and the permission questions come from Claude Code.

Open it with `koi chat`; `koi init` and a new project in the dashboard open it in setup mode. The dashboard server can already start it and connect to its
terminal ([below](#from-the-dashboard)); in the dashboard it is the **kAI** button, see [dashboard.md](dashboard.md#the-kai-panel).

## Open it: `koi chat`

```sh
koi chat
```

It needs a terminal, Docker and your Claude login. It starts the container when needed and connects your
terminal to kAI's session. The first time, and after a koi update, it builds the image first, which can take a
few minutes. There is one session for all projects; two terminals show the same chat.

- **Leave:** `/exit`. You are back in your terminal; the next `koi chat` continues the chat.
- **Leave while it works:** Ctrl-b, then d. Inside your own tmux, press Ctrl-b twice, then d. kAI goes on.
- **Stop it:** `koi down`. The chat is kept, and the next `koi chat` continues it.

| Message | What to do |
|---|---|
| `needs a terminal` (exit code 2) | do not run it from a script or a pipe |
| `kAI needs Docker, ...` | install or start Docker |
| `kAI needs an API key: set ... in ...` | add the key to the file it names (only with `billing.mode: api`) |
| `kAI's secrets guard stopped it: ...` | run `koi chat` again; see [the guard](#what-kai-can-see) |
| `its terminal did not open within 10 seconds` | look at `docker logs koi-kai` |

## Setup mode: `koi init`

`koi init` in a terminal asks for the project's AI tool, registers the project, then opens a new chat in its own tmux window, named after the
project. The chat starts with a prompt (`src/koi/kai/setup_prompt.md`) that names the project, its path and
whether it is empty, and for [an existing project](getting-started.md#an-existing-project) that only small changes
are wanted, so kAI does not propose to modernise it, nor auto-merge, a dev branch or releases by koi unless you ask. Older chats stay: `/resume` lists them. With several
chats open a bar at the bottom names them: Ctrl-b then w picks one. Other tmux keys, such as opening a plain shell, are off.

1. kAI reads the settings and the repository (CLAUDE.md, package.json, pyproject.toml, Makefile, CI, `.env.example`).
2. It asks what it cannot detect, and shows each change with the reason.
3. After your yes it runs koi commands such as `koi set config`; Claude Code asks for permission each time.
4. It ends with the project's settings and a short summary.

If the project has a UI, or will have one, it also asks: "Do you want to see design changes before they merge?" The default is no. With yes
it switches to the workflow [`design`](workflow.md#workflow-presets-default-and-design): [design work](workflow.md#approval-gates) then waits for your OK.

### Your project's own tools

If the repository needs a program that the agents' image lacks and koi does not detect (a game engine, Flutter, LaTeX, an in-house script), kAI looks for it in the repository's own files and proposes it: the exact install steps and a check command. It pins a version and its checksum only when the repository or the tool's own release page says them, and never invents one. It shows every line and asks; after your yes it declares the tool with `koi set project-tool`. The image is built only after another yes, in Needs you (row `PROJECT-TOOLS`). Secrets are never in the steps: kAI only names the one you add to your `.env` file. Out of scope: tools that need a graphics card, a licence login, macOS or Windows. On the local runner kAI only tells you what to install on your computer. Details: [project tools](project-tools.md).

In an empty repository it also asks what the project is, proposes a stack and files one "Project skeleton" ticket
after your yes. Otherwise it files no ticket. It never asks for a secret: it names the file to put it in.

There is no separate setup command for later. Open `koi chat` and say "set up NAME" or "change the check command".
Rules are the project's [house rules](roles.md#house-rules): say "add a rule" and kAI proposes one, then runs `koi create rule` after
your yes. It can also show you the rules agents propose (`koi get todo`) and accept or dismiss them as you say. [Deploys](deploy.md) are settings you add yourself; kAI proposes the text.

To change the steps a ticket goes through, see [Change the workflow](#change-the-workflow). To turn the OK for design changes on or off
later, say "ask me before a design merges" or "stop asking me about designs". If you have a workflow of your own, kAI changes only that step in it.

If kAI cannot start, or the project uses another AI tool and no Claude credential is set, `koi init` asks [a few questions](getting-started.md#koi-init) instead.

### Skills

Ask "which skills do I have and who uses them?" and kAI answers with a short table (`koi get skills`). It can also add, assign and remove
[skills](roles.md#skills): "add this design skill for whoever builds the UI", with a GitHub address or a folder. For a skill from
GitHub it first tells you what the text asks agents to do, the licence and the scripts, and adds exactly that version after your yes.
A folder works when it is in a project's repository or in `~/.koi`; kAI cannot see others and gives you the command to run on your computer.

Ask "which skills would help here?" and kAI looks at the languages, frameworks and kind of project and suggests at most three, each with
what it does, why it fits and which role gets it. "None needed" is a normal answer. In a setup chat it suggests one only if it clearly fits.

- **Public skills** are looked up at that moment: address, licence, scripts and the date of the last commit.
- **Your own Claude skills and plugins**: kAI asks first, and it never sees `~/.claude`, because settings and keys are in the same
  folder. It gives you a command that lists only the file names, and then the `koi create skill PATH` line for one that fits. After that it
  tells you what the skill says before a role gets it.

### A new project from the dashboard

"What do you want to build?" on the Pond creates the project, files your idea as a ticket and then opens the same kind of chat
in the kAI panel. kAI knows your idea and its ticket, so it files none: it talks about the stack, the commands and who
merges, while the agents can already work. The first time, its image is built, which takes minutes; koi goes on meanwhile.

| When | What happens |
|---|---|
| Docker is missing or kAI cannot start | the project and the idea are there, and the page says why. Fix it and open kAI: the setup chat opens then. koi forgets it when it restarts: say "set up NAME" in kAI |
| subscription without a Claude token | kAI opens with Claude Code's login screen |
| the project uses another tool and no Claude credential is set | kAI is not opened, and the page says so |
| the name is taken | nothing is created; the page says so and keeps your text |
| the dashboard cannot show the terminal (`koi dash --local`) | the setup chat is in `koi chat` |

## Change the workflow

Say what you want in your own words. kAI shows you the steps before and after, and saves nothing until you say yes.

> **You:** Add a tester after the review.
>
> **kAI:** That needs a new role. This is the text of `my-tester`: "You test one change that is already built and
> reviewed. ..." Save it?
>
> **You:** Yes.
>
> **kAI:** Before: Ideas → Ready → Building → Review → Merging → Done.
> After: Ideas → Ready → Building → Review → **Testing** → Merging → Done. When the test fails, the ticket goes back to
> Building. Shall I save it?
>
> **You:** Yes.
>
> **kAI:** Saved.

And back:

> **You:** Go back to the default.
>
> **kAI:** Before: Ideas → Ready → Building → Review → Testing → Merging → Done.
> After: Ideas → Ready → Building → Review → Merging → Done. Shall I save it?
>
> **You:** Yes.
>
> **kAI:** Saved. The role `my-tester` is still there, but no step uses it.

kAI gets both lists from `koi set workflow --from - --dry-run` or `koi set workflow default --dry-run`, which run every
check and save nothing ([workflow](workflow.md#your-own-stages-and-roles)). Claude Code asks for permission for the preview and again for the command that saves.
When tickets are in a step that goes away, kAI asks where to put them. By hand: [your own stages and roles](workflow.md#your-own-stages-and-roles).

## koi commands inside the container

kAI runs the same `koi` command, with `KOI_KAI=1` set. `src/koi/kai/inside.py` lists what works there; for the verbs the table in `src/koi/things/` says it per thing.

| Works | Refused: "run this on your computer: koi ..." |
|---|---|
| `status`, `get`, `describe`, `run digest`, `logs` | `up`, `down`, `chat`, `dash`, `init`, `update`, `uninstall` |
| `idea`, `create`, `set`, `delete`, `retry`, `pause`, `resume`, `approve`, `answer` (each asks you first) | `create project`, `create release`, `create device`, `delete device`, `run job` |
| `create skill`, `delete skill` | `edit`, which needs an editor (koi names the `set` command that does the same); `create skill` of a folder kAI cannot see |
| `create mcp`, `set mcp`, `delete mcp`, without the health check afterwards | `run mcp`, `run image`, `run brain`, `run ci-check`, and everything about `tool` (there: `koi set config new_project_tool NAME`) and `service` |
| `doctor`, for what can be checked there | setting a secret |

- **Running or stopped** comes from the age of `state/state.json` (at most 60 seconds), because the container
  cannot see the host's processes. During a very long step of koi it can say "stopped" for a moment.
- **Secrets** are shown as `hidden from kAI`, never as missing. `koi create mcp` saves the server without its
  secret value and names the file to put it in.
- **`koi doctor`** says what it did not check (Docker, images, MCP servers, secrets) and does not change the
  health alerts of `koi status`.

Closing or pausing a ticket here only changes the ticket; the koi on your computer then
[stops its agent](tickets.md#closing-or-pausing-a-ticket). kAI needs no access to Docker for that.

## The container: `koi-kai`

One container per koi install, for every project. `koi.kai.container.ensure()` starts it and `koi down` stops
it. Its image `koi-kai:latest` is the agent image (built first when missing) plus tmux, koi and koi's docs.
Claude Code runs in the tmux session `kai`, so closing the terminal does not end it. It continues the last
chat when there is one. After `/exit` every terminal that
shows kAI is disconnected (the dashboard closes its panel), and Claude Code starts again when kAI is opened. When it
ends with an error, the terminal stays open: press Enter to start it again.

The container is kept while nothing changed. It is recreated, and the chat continued, when koi's code, the
list of projects, the `.env` files, `kai.model` or the billing mode changed. koi checks this each time kAI is
opened. An `.env` file counts as changed when it is new, replaced, or deleted and made again; an edit in place
keeps the container (except on a disk that stores no creation times).

It gets the Claude login of the machine-wide billing mode: `CLAUDE_CODE_OAUTH_TOKEN` (subscription) or
`ANTHROPIC_API_KEY` (api) from `config/secrets.env` or your environment, not from a project's `.env`. If you
edit the token in place, run `koi down` once so that kAI gets the new one.

On a subscription, kAI can also have a login of its own:

- **No token yet:** kAI opens with Claude Code's login screen. Open the link with Ctrl+click (or press `c` to copy it), approve in the browser and
  paste the code. koi's agents still need the token.
- **With a token:** type `/login` in kAI to switch. Its own login then comes first; `/logout` goes back to the token.
  Claude Code features that need to know your plan, such as `/buddy`, need this login.

This login is kept in `~/.koi/kai/.claude` and gives kAI more access to your Claude account than the token, which is
only for running Claude. Agents never get it. Unlike agents, kAI also sends Anthropic Claude Code's usual usage
statistics and error reports; set `DISABLE_TELEMETRY` and `DISABLE_ERROR_REPORTING` to `1` under `env` in
`~/.koi/kai/.claude/settings.json` to stop that (some features then stay off).

`koi uninstall` also removes the image and the docker volume `koi-kai-run`. That volume is shared with
the dashboard container for kAI's terminal; no network port is opened.

## Terminal server

For developers: how a browser terminal reaches the tmux session. The dashboard container has no Docker
access, so koi-kai runs a small server (`koi.kai.term`) on the unix socket `/run/koi-kai/term.sock`, in the
volume `koi-kai-run`. The socket has mode 600 and there is no other check: whoever connects controls kAI, so
the dashboard must check the device and the `Origin` before it forwards a browser. `session.sh` starts the
server again when it crashes.

The protocol is WebSocket (RFC 6455, version 13, no extensions or subprotocols, any path). Each connection
gets its own `tmux attach`, so several browsers show the same session.

| Direction | Frame | Meaning |
|---|---|---|
| browser to server | binary | keyboard input, as bytes |
| browser to server | text | `{"type":"resize","cols":N,"rows":N}`, whole numbers, kept within 2 to 500; anything else is ignored |
| server to browser | binary | raw terminal output. A frame can end inside a UTF-8 character: use a streaming decoder, or give xterm.js the bytes |
| server to browser | ping | every 30 seconds; browsers answer by themselves |

Send a resize right after the connection opens; until then the terminal is 80 by 24.

| Close code | When |
|---|---|
| 1000 | the terminal ended (for example detached from tmux) |
| 1002, 1007, 1009 | broken frame, text that is not UTF-8, message over 1 MB |
| 1013 | the session `kai` was not there within 10 seconds; try again later |
| none (connection lost) | no answer to a ping before the next one, or the server crashed; connect again |

Before the upgrade the server can answer `400` or `426` (not a WebSocket request) or `503` (8 connections are
already open). A slow browser pauses only its own terminal and loses no output. When a browser goes away, only
its `tmux attach` ends; the session keeps running. Terminal content is never logged.

## From the dashboard

For developers: `src/koi/web/api_kai.py`. Who may connect: [the dashboard](dashboard.md#who-can-open-kais-terminal).

| Request | What it does |
|---|---|
| `GET /api/kai` | `{state, message}`, see below |
| `POST /api/kai/open` | asks koi to start kAI, or to refresh it when koi's code or the projects changed; returns the same as `GET`. Call it each time the panel opens |
| `GET /api/kai/ws` | the terminal, as `new WebSocket(url, ["koi-kai", TOKEN])`; the protocol is [the terminal server's](#terminal-server) |

| State | Meaning |
|---|---|
| `ready` | the terminal accepts connections |
| `starting` | koi is starting it; the first time it builds an image, which takes minutes. While koi is busy with another step, it says with what |
| `stopped` | not running. The message says so when koi itself is stopped: `koi up` or `koi chat` |
| `error` | the last start failed; the message says why. A start that takes over 15 minutes counts as failed |
| `unavailable` | this dashboard has no access to the volume (`koi dash --local`): use `koi chat` |

The dashboard has no Docker access, so `open` queues a `kai_start` request. The running koi handles it in the
background (`src/koi/kai/requests.py`) and writes its progress to `~/.koi/state/kai.json`. A `new_project` request with
`setup: true` starts kAI the same way and then opens the setup chat; a failure is one more result in `state/requests/done/`
(with `setup`: the project). A refresh recreates
the container and ends open terminals: when the connection is lost, connect again once the state is `ready`.

Before the upgrade the dashboard answers `401` (device not paired), `403` (wrong host, origin or token), `400` or
`426` (not a WebSocket request), `503` (kAI is not running, or 8 terminals are open) or `502` (the terminal server
did not answer). A browser shows all of these to the page as close code 1006.

## What kAI can see

| Path | Access |
|---|---|
| `~/.koi` (settings, boards, run history) | read and write |
| `config/secrets.env`, `config/projects/*.env`, editor copies of them (`secrets.env~`) | hidden: reads as empty |
| `state/config-backups/*.env`, `state/backup-*.tar.gz` (archives of an earlier koi with `.env` files) | hidden: reads as empty |
| `state/backups/` ([backups](storage.md#backups)) | hidden: an empty folder |
| `removed/` ([deleted projects](cli.md#delete-a-project)) | hidden: an empty folder |
| every project's repository, at its real path | read-only |
| `.env` and `.env.*` at the root of a repository | hidden, except `.env.example`, `.env.sample`, `.env.template` |
| koi's docs, `/opt/koi/docs` | read-only |
| your home folder, `~/.ssh`, the Docker socket | not there |
| the network | yes |

A repository that is or contains your home folder, a credentials folder or koi's settings is not mounted; koi
prints why when it starts kAI. A missing repository is skipped the same way.

**The guard.** A hidden file can become visible while kAI runs: a new project adds an `.env`, or your editor
saves `secrets.env` by replacing the file, which removes the cover. A guard in the container checks the
files under `~/.koi` every 2 seconds and stops the container when one can be read. The next start hides it
again and continues the chat. A new `.env` that only has comments and empty `KEY=` lines may stay.

What is left open:

- For up to about 2 seconds, until the guard's next check, such a file can be read.
- The guard does not watch repositories. An `.env` that appears or is replaced there while kAI runs can be read
  until kAI is opened again (koi then recreates the container) or `koi down`.
- An `.env` in a subfolder of a repository is not hidden.
- Claude Code itself has the Claude login in its environment, as in every agent container.

## Home folder: `~/.koi/kai/`

`koi.kai.home.ensure_home()` creates and refreshes it (mode 700). The parts that start kAI call it. A file is
written only when its content changes.

| File | What it is | Who owns it |
|---|---|---|
| `CLAUDE.md`, `.claude/CLAUDE.md` | the brief: what koi is, the six places, commands, the projects' repositories | koi, rewritten |
| `.claude/settings.json` | Claude Code permissions | shared: koi only touches its own rules |
| `.claude/koi-rules.json` | the list of koi's own rules, so old ones can be removed | koi |
| `.claude.json` | first-start state (skips the theme and login screens) | Claude Code; koi only creates it |

Chat history and everything else in the folder is never touched.

## What runs without a question

Only koi commands that read: every `get` and `describe`, `status`, `logs` and `-h`. Each also exists as `koi -p NAME ...` for every project. Everything that changes
something gets Claude Code's permission question, which is your confirmation. `koi doctor` asks too,
because it calls Claude to check your usage.

Reading `config/secrets.env`, `config/projects/*.env` and their backups is denied. koi does not accept the
folder trust question for you and does not skip permissions.

You can add your own rules to `settings.json`; koi keeps them. If the file is not valid JSON, koi leaves it
alone and reports a warning.

## Model

`kai.model` (machine-wide, default `opus`):

```sh
koi set config kai.model sonnet
koi get config kai.model
```

The terminal has its own day and night colours, which follow the theme button while the panel is open. Its cursor does not blink.
