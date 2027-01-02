---
title: The agent image
description: The container agents run in, its browser, and when it is rebuilt.
group: howto
---

# The agent image

With the docker runner every agent runs in the `koi-agent` image. It has the agent CLIs you pick, headless Chromium and `koi-shot`.

| Command | Does |
|---|---|
| `koi run image` | builds the image (again) |
| `koi run image --tools claude,codex` | picks the agent CLIs (default: Claude Code only) |
| `koi run image --no-browser` | leaves the browser out: smaller image |
| `koi doctor` | checks Docker, the image, its browser, and that a container starts |

Your own `~/.claude` (CLAUDE.md, agents, skills, hooks, MCP) never reaches agents; only the repository's `.claude/` applies. The local runner therefore needs `CLAUDE_CODE_OAUTH_TOKEN` in `~/.koi/config/secrets.env` too. The test command (`commands.verify`) runs with your normal environment there.

On Linux `koi doctor` also warns when the running kernel has no modules in `/lib/modules`: reboot.

## Rebuilds

- `koi doctor`, `koi status` and the dashboard warn when the image is older than koi's code.
- The idle job `image_rebuild` (`koi get jobs`) rebuilds it on its own. The old image works until the new one is built.
- Builder and uiux runs wait while such a rebuild is due.
- `koi update` rebuilds with the same tools.
- An image of your own (`runner.image`) is used as is and never rebuilt.
- A Docker problem is not the ticket's fault: see [the Docker gate](docker-gate.md).

Your project needs an old language version or extra tools? See [the project's image](getting-started-versions.md).

## Screenshots: `koi-shot`

Agents use it to check a page they serve inside their container. The pictures go to `out/shots/` and are part of the ticket's proof.

```
koi-shot http://localhost:8000 --size 390x844 --locale es-ES --click "#menu" --wait-for ".ready" --out out/shots/home.png
```

- `--text` also prints the visible text. `--scale` is 0.5 by default.
- Animations show finished. To see what happens on the way, use a film strip.
- Only `localhost`, `127.0.0.1`, `[::1]` and `file://` addresses are allowed.

## Film strips and states

| Option | Picture |
|---|---|
| `--strip click:SELECTOR` | 8 frames over one second, before, during and after the press |
| `--strip hover:SELECTOR`, `focus:SELECTOR` | the same for hover or keyboard focus |
| `--strip scroll` or `scroll:SELECTOR` | while scrolling |
| `--strip none` or `none:SELECTOR` | an animation that runs by itself |
| `--states SELECTOR` | normal, hovered, focused and pressed side by side |

| Option | Changes |
|---|---|
| `--frames` (2 to 24), `--ms` (50 to 10000) | number of frames, length |
| `--area SELECTOR` or `--area page` | shows more than the element and 24 px around it |
| `--slow N` | slows CSS animations; also a page with a canvas or video |
| `--click SELECTOR` | runs before the strip, for example to open a menu |

Each frame has its time in ms. `=` in a label means nothing changed, so `hovered = normal` shows a missing hover style. Script effects do not slow down, and the strip says so.

Runs of tickets that change a user interface are asked for both pictures ([design guide](roles.md#design-guide)).
