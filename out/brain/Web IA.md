---
updated: 2026-12-15
tags: [koi, web, dashboard, ia]
---

# Web information architecture (T-256)

Part of [[Map - Web]]. Five places replace 11 tabs plus one long page; nothing was removed. Routes: `#/<place>[/<view>]` (`parseRoute` / `applyRoute` in `index.html`).

## Audiences
- **Glance** (is it fine?): header (supervisor state, usage meters, Stop all) and Home.
- **Act** (something needs me): Home, Needs you, idea box, decisions.
- **Review** (what did the team do?): Board, Activity (runs, history, release).
- **Steer** (change how it works): Settings (settings, workflow, MCP, maintenance).
- **Understand** (why / how much?): Insights (models), Activity runs (overhead and cost), Settings project summary.

## Places
| place | views (route) | serves |
| --- | --- | --- |
| Home `#/home` | Needs you, sweeps, decisions, idea box, projects, agents, events, add repo | glance, act |
| Board `#/board` | `board`, `deps` | review |
| Activity `#/activity` | `runs`, `history`, `release` | review |
| Insights `#/insights` | `models` | understand |
| Settings `#/settings` | `settings`, `workflow`, `mcp`, `maintenance`, `summary` | steer, understand |

## Rules
- A view belongs to exactly one place; rarely used ones (maintenance, summary) are last in the row.
- Pane ids (`tab-*`) and old element ids are unchanged, so existing JS works. Per-project views show the project selected in the header.
- Home cards carry `home-only`; other places hide them by CSS (`body[data-place]`).
- Layout: sidebar >=1100px, rail 701-1099px, bottom bar (5 items, safe-area) <=700px.
- Left for ticket 03: redesign Home; move the cost overhead panel to Insights; usage as its own view.
