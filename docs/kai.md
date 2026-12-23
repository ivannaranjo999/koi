# kAI

kAI is the assistant for using koi: Claude Code in a terminal that knows what koi is. koi does not build
its own chat: history, `/resume`, `/model` and the permission questions come from Claude Code.

This page describes what exists now: kAI's container, its home folder and its model setting. Nothing opens
it yet: `koi chat` and the dashboard panel come next.

## The container: `koi-kai`

One container per koi install, for every project. `koi.kai.container.ensure()` starts it and `koi down` stops
it. Its image `koi-kai:latest` is the agent image (built first when missing) plus tmux, koi and koi's docs.
Claude Code runs in the tmux session `kai`, so closing the terminal does not end it. It continues the last
chat when there is one. When you exit Claude Code, press Enter to start it again.

The container is kept while nothing changed. It is recreated, and the chat continued, when koi's code, the
list of projects, an `.env` file, `kai.model` or the billing mode changed. koi checks this each time kAI is
opened.

It gets the Claude login of the machine-wide billing mode: `CLAUDE_CODE_OAUTH_TOKEN` (subscription) or
`ANTHROPIC_API_KEY` (api) from `config/secrets.env` or your environment, not from a project's `.env`. If you
edit the token in place, run `koi down` once so that kAI gets the new one.

`koi system uninstall` also removes the image and the docker volume `koi-kai-run`. That volume is shared with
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

## What kAI can see

| Path | Access |
|---|---|
| `~/.koi` (settings, boards, run history) | read and write |
| `config/secrets.env`, `config/projects/*.env`, editor copies of them (`secrets.env~`) | hidden: reads as empty |
| `state/config-backups/*.env`, `state/backup-*.tar.gz` (old `.env` files) | hidden: reads as empty |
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

`koi.kai.ensure_home()` creates and refreshes it (mode 700). The parts that start kAI call it. A file is
written only when its content changes.

| File | What it is | Who owns it |
|---|---|---|
| `CLAUDE.md`, `.claude/CLAUDE.md` | the brief: what koi is, the six places, commands, the projects' repositories | koi, rewritten |
| `.claude/settings.json` | Claude Code permissions | shared: koi only touches its own rules |
| `.claude/koi-rules.json` | the list of koi's own rules, so old ones can be removed | koi |
| `.claude.json` | first-start state (skips the theme and login screens) | Claude Code; koi only creates it |

Chat history and everything else in the folder is never touched.

## What runs without a question

Only koi commands that read: `status`, `ls`, `show`, `logs`, `todo ls`, `todo show`, `project ls`,
`workflow show`, `config ls`, `config get`, `config path`, `usage`, `cost`, `models`, `digest` (without
flags) and `-h`. Each also exists as `koi -p NAME ...` for every project. Everything that changes
something gets Claude Code's permission question, which is your confirmation. `koi doctor` asks too,
because it starts the configured MCP servers.

Reading `config/secrets.env`, `config/projects/*.env` and their backups is denied. koi does not accept the
folder trust question for you and does not skip permissions.

You can add your own rules to `settings.json`; koi keeps them. If the file is not valid JSON, koi leaves it
alone and reports a warning.

## Model

`kai.model` (machine-wide, default `opus`):

```sh
koi config set kai.model sonnet
koi config get kai.model
```
