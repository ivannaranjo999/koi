---
updated: 2026-12-15
tags: [koi, web, dashboard, map]
---

# Web dashboard

The local dashboard (`koi dash`, also started by `koi up`) and its optional LAN listener. One handler serves two ports. Back to [[Map]]; the engine it reads is in [[Map - Engine]], the `koi` command in [[Map - CLI]].

## Files
| path | purpose |
| --- | --- |
| `src/koi/web/server.py` | HTTP handler and routes (`GET`/`POST`/`PUT`/`DELETE`; `post_action`, `device_action`, MCP API `mcp_view`/`mcp_action`), `LanConfig`, `make_server`; serves `/pair` (pair.html), `/koi.css` (also before pairing on the LAN port), `/qr.js`, `/favicon.svg` |
| `src/koi/web/static/koi.css` | the design system and all page styles: tokens (light/dark), base components, motion presets, phone rules (`@media (max-width: 700px)`); see [[Map - Design System]] |
| `src/koi/web/static/index.html` | the page markup + JS: board, drawer, shell nav (`nav.shell`), place routing, tabs (Settings, Workflow, MCP, History, Release), Needs you, header LAN badge and theme toggle, Settings "Phone access" card; no `<style>` |
| `src/koi/web/static/pair.html` | mobile pairing page at `/pair` on the LAN port: code + optional name, `POST /api/pair`, redirects to `/` |
| `src/koi/web/static/qr.js` | client-side QR encoder (`KoiQR.encode`, byte mode, level M, versions 1-10); no network |
| `src/koi/lan.py`, `src/koi/devices.py` | private addresses, Host allow-list, pairing codes, device cookies (T-161) |
| `tests/test_web_mcp.py` | MCP API: CRUD, project scope, secret sentinel, approval gate (T-194) |
| `tests/test_dashboard_nav.py` | shell: five places, every tab in one place, a11y hooks, nav CSS (T-256) |
| `tests/test_dashboard_design.py` | design checks: no JS animation, `@supports`+reduced-motion guards, themes, AA contrast of tokens |
| `tests/test_web_static.py`, `tests/test_web_qr.py`, `tests/test_web_lan.py` | markup and CSS checks, encoder checks under node (skipped without node), LAN and pairing routes |

## Status and gotchas
- 2026-12-15 ([[T-256]]): shell with five places and hash routes, see [[Web IA]]; `#placeH` gets focus on route change; tab buttons keep `data-tab` and pane ids `tab-*`; `showTab` waits for the first `refresh()` so deep links have a project.
- 2026-12-15 ([[T-255]]): gotcha: `koi.css` styles bare `main` as the dashboard 2-column grid; any other page (`pair.html`) must reset `grid-template-columns`, `padding`, `margin` on its `main`.
- 2026-12-15 ([[T-255]]): CSS moved out of `index.html` into `koi.css`; tests that grep CSS read `koi.css`. `tests/test_dashboard_design.py` forbids JS scroll/rAF/IntersectionObserver motion.
- 2026-12-11 ([[T-195]]): MCP tab in `index.html` (`loadMcp`, `renderMcp`, `mcpForm`, `mcpStage`) on the T-194 API; `api(path, body, method)` now takes PUT/DELETE; secret inputs are never pre-filled. Tests in `tests/test_web_static.py`.
- 2026-12-11 ([[T-194]]): MCP JSON API (`/api/mcp*`) reuses `mcp_cli` helpers; secrets write-only via `secrets` body key; `approve: true` gates writes_outside_repo; `approved_stages` is never settable directly. See [[Map - CLI]].
- 2026-12-11 ([[T-163]]): header badge `LAN: on · host:port` from `GET /api/lan` (hidden when off); Settings "Phone access" card on the local page only (switch = `dashboard_lan` via `POST /api/settings`, pair code + QR + 5-min countdown via `/api/devices/pair-code`, device table with Revoke / Revoke all). The QR encodes only the `/pair` URL, never the code. Gotcha: `lan_status` reads config, so the badge says "on after a restart" until koi restarts.
- 2026-12-11 ([[T-161]]): optional LAN listener (`KOI_LAN_PORT`, `KOI_LAN_HOSTS`): exact Host allow-list, `koi_device` cookie always required on the LAN port, `/pair` and `POST /api/pair` rate-limited, `/api/devices*` local-port only.
- Needs you panel (T-105): `POST /api/actions/<ticket>/<id>/resolve`; Needs your decision panel answered via retry note.
- Times (T-113): one format from the browser locale (`fmtTime`, `relTime`, `relEl`); tests `tests/test_dashboard_time.py`.
- Top bar disk size from `overview().disk`, walked at most every 10 min (T-049).
- Board cards: one role tag from `server.role_tag` (T-114, `tests/test_web_role_tag.py`); Done collapsed; columns sort by priority (T-045).
- Ticket detail: `blocked` block; parts degrade to empty plus `warnings` when the repo is not visible (T-122).
- History tab: `/history`, `/commits/<sha>` read git, else the supervisor's `history.json` (T-047, T-063).
- Settings tab edits through `koi.settings` (T-072, [[Map - CLI]]).
- Workflow tab (T-092): stage and role prompt editors; shares `ops.workflow_removal` / `workflow_move` with the CLI.
- Run drawer shows `out/shots/` images (T-184, `tests/test_web_shots.py`).
- Subscription projects label costs "API-equivalent" via `billing_mode` (T-115, `tests/test_web_billing.py`).
- A 403 on POST makes the page re-read its token from `/` and retry once (T-044).
- Pairing flow gotcha: the LAN page never renders the Phone access card, so a phone cannot manage devices.
