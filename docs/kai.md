# kAI

kAI is the assistant for using koi: Claude Code in a terminal that knows what koi is. koi does not build
its own chat: history, `/resume`, `/model` and the permission questions come from Claude Code.

This page describes what exists now: kAI's home folder and its model setting. The container, `koi chat`
and the dashboard panel are not there yet.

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
