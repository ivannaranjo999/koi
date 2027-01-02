---
title: Getting started
description: The first run with Claude, Codex, Copilot, Gemini or your own model.
group: start
---

# Getting started

Read this after the [quick start](../README.md#quick-start). Next: [`koi init`](getting-started-init.md), [existing projects](getting-started-existing.md), [update and uninstall](getting-started-upkeep.md).

## First run

You need one of the five AI tools.

| | Claude | Codex |
|---|---|---|
| Install koi for it | `install.sh --tool claude` | `install.sh --tool codex` |
| Sign in | `claude setup-token`, token into `CLAUDE_CODE_OAUTH_TOKEN=` | `codex login`, or `OPENAI_API_KEY=` |
| In your repository | `koi init --tool claude` | `koi init --tool codex` |

| | GitHub Copilot | Google Gemini |
|---|---|---|
| Install koi for it | `install.sh --tool copilot` | `install.sh --tool gemini` |
| Sign in | `COPILOT_GITHUB_TOKEN=` ([which token](executors.md#copilot-specifics)) | `GEMINI_API_KEY=`, or Login with Google in `gemini` |
| In your repository | `koi init --tool copilot` | `koi init --tool gemini` |

| | Your own model (`local-ai`) |
|---|---|
| Install koi for it | `install.sh --tool local-ai` |
| Before the first run | a running server with a model ([local AI](local-ai.md)) |
| In your repository | `koi init --tool local-ai --local-model qwen2.5-coder:14b` |

- The `KEY=value` lines go into `~/.koi/config/secrets.env`.
- With `curl`: `curl -fsSL .../install.sh | sh -s -- --tool codex`.
- For `--runner local` you also need the tool's CLI on your machine ([executors](executors.md#what-koi-doctor-checks-per-tool)).
- koi reads the limits of a Claude subscription itself. For the other tools you can set [`tool_limits`](executors.md).

Then, for all five:

```sh
koi doctor                       # no check should fail
koi idea "what you want built"
koi up -d                        # the dashboard: http://localhost:7777
```

**kAI needs Claude.** The setup chat and `koi chat` run on Claude only. Without a Claude login, `koi init` asks [short questions](getting-started-init.md#the-short-questions) instead. Agents and the dashboard do not need it.

## From the dashboard

With no projects yet, the Pond asks "What do you want to build?". One answer creates the project in your projects folder, files the idea and opens kAI's [setup chat](kai.md#a-new-project-from-the-dashboard). Without Docker or a Claude login the project and the idea are created all the same.

The dashboard creates new projects only. To add a repository you have, run `koi init` in its folder, or `koi create project --repo PATH`.

## The AI tool of this machine

`install.sh` runs `koi set tool`. It looks for the tools on your machine, asks once which one new projects use, saves it as `new_project_tool` and prints the login step. It never asks for a token or key.

| Situation | What happens |
|---|---|
| `KOI_TOOLS=codex,claude` or `--tool codex,claude` (the option wins) | no question; the first is saved, all go into the agent image |
| a terminal, also with `curl ... \| sh` | one question; Enter takes the tool found here |
| no terminal | the tool found here (claude first); if none, claude, and nothing is saved |
| a choice is already saved, or there are projects | no question, nothing changes |

- An unknown tool name gives a warning and the install goes on.
- `install.sh` also creates `~/.koi/config/secrets.env` (mode 600, no values).
- `koi get tool` shows the login step again; `koi set tool NAME` changes the choice. Existing projects keep their tool.
- If `KOI_VERSION` names a release older than the installer, it skips the AI tool and the agent image and names that release's `install.sh`.
