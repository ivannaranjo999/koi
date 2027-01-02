---
title: Update, check and uninstall
description: koi update, koi doctor and koi uninstall.
group: howto
---

# Update, check and uninstall

## Update

```
koi update                      # the newest release (`main` if there are no releases)
koi update --version 0.3.0      # that release
```

- It uses the method `install.sh` used (`uv`, `pipx` or `~/.koi/venv`).
- It rebuilds only the images whose code changed, and restarts koi if it was running.
- What was installed, and how, is in `~/.koi/state/install.json`. Without that file (a clone with `pip install -e`) update with `git pull` and `pip install -U` yourself.
- With `git.self_update` on, koi updates itself the same way after merging a change to itself.
- The installed koi does not need the clone you installed from.

## Check: `koi doctor`

It checks Docker, the agent image, the logins of your AI tools, MCP servers, skills, jobs, CI versions, ticket files, the last [test results on GitHub](merging.md#tests-on-github) and the size of the [runs folder](storage.md#how-long-run-folders-stay). [What it looks like](glance-more.md#koi-doctor).

A `runtime parity` warning means the command, the running koi and the dashboard container are not the same version. Fix: `koi down && koi up`, or `koi dash`.

## Uninstall

```
koi uninstall --dry-run         # list what would happen
koi uninstall
```

In this order it:

1. stops koi
2. removes containers named `koi-*`, koi's images and the volume `koi-kai-run`
3. removes the login service, if installed
4. uninstalls the program, and `~/.local/bin/koi` if it is koi's

Your data in `~/.koi` (tickets, history, `.env` tokens) is **kept**. In a terminal koi asks whether to delete it; `--purge` deletes it without asking, `--no-input` keeps it.

Your project repositories are never touched. If one is inside `~/.koi`, koi keeps that folder.
