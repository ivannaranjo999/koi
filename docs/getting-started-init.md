---
title: koi init
description: What koi init does, the questions it asks and what it detects.
group: start
---

# `koi init`

Run it in your repository. In a terminal it asks which [AI tool](executors.md) the project uses, registers the project with what koi detects and opens [kAI](kai.md#setup-mode-koi-init) in a new chat. kAI reads the repository, asks only what koi could not detect, shows the changes and makes them after your yes.

Nothing merges by itself unless you pass `--auto-merge` or say so in the chat.

## What it does

| Situation | What `koi init` does |
|---|---|
| empty repository, also without commits | works; kAI asks what the project is and proposes a stack, settings and a first ticket |
| repository with code and a history | sets it up as [an existing project](getting-started-existing.md): small changes only |
| files but no commit yet | works, commits nothing and says that you must commit first |
| empty folder without git | offers to run `git init` |
| folder with files but without git | stops and prints the `git init` command |
| `--yes`, `--no-input` or no terminal | detected defaults and your flags, no questions, no AI |
| kAI cannot start (no Docker, or API mode without a key) | says why and asks the short questions |
| the project uses another tool and no Claude token or key is set | asks the short questions; never asks for a Claude login |
| kAI fails after the project was registered | the project stays; `koi chat` opens kAI later |
| the repository is already a project | points to `koi chat` |

It asks for a project name only when the folder's name cannot be used or is taken.

## The short questions

The default is in brackets; Enter accepts it.

```
AI tool for this project: claude, codex, copilot, gemini, local-ai (found here: codex) [codex]:
Project name [your-project]:
Merge by itself after review and tests? (y/N):
Test command to verify merges (empty = none) [python3 -m pytest -q]:
Release branch (work happens on a separate dev branch) [main]:
Runner: docker (isolated) or local [docker]:
```

For scripts, pass flags (`--name --tool --auto-merge --verify --runner --branch`) or `--yes`. `koi create project --repo PATH` always asks the short questions and never opens kAI.

**The AI tool.** The default is `new_project_tool` if set, else `claude` if its CLI is there, else the first other tool found, else `claude`. `--tool NAME` skips the question.

- `local-ai` needs a model: koi suggests the ones your server lists, or pass `--local-model` (and `--local-url`). Without a terminal a missing model is an error and nothing is created.
- Change the tool later with `koi set config tool NAME`.

## What is detected

| What | From |
|---|---|
| Test and install commands | `.github/workflows`, `.gitlab-ci.yml`: the first test command they run |
| without CI | `package.json`, pytest files, `Makefile`, `go.mod`, `Cargo.toml` |
| Branch | `main`, `master` or the current one |
| Language versions | [version files, CI, Dockerfile and build files](getting-started-versions.md) |
| Data | databases and data folders; you choose which ones agents may use ([data](data.md)) |

`koi doctor` shows the test commands, where they come from and the versions CI uses.

## At the end

koi runs `koi doctor` and prints **NEXT STEPS** with only what is still missing: the login of your AI tool, the agent image, Docker, a git remote, `koi up -d`. It also shows how to give the first idea and the dashboard's address.

## A new project from an idea

`koi create project NAME --idea "…"` starts a new project from the terminal.
