---
updated: 2026-12-12
tags: [koi, map]
---

# koi: map

Start with [[Brief]]. Open only the note for the area you touch.

## Areas
- [[Map - Engine]]: coordinator state machine, scheduler, SQLite store, tickets, config, release.
- [[Map - Runners]]: run layout, generated `ctx/run.sh`, Docker and local runners, git work on the host.
- [[Map - Budget]]: subscription (`/usage`) and API budgets.
- [[Map - Brain]]: the project brain: assemble, validate, stage, apply.
- [[Map - Skills]]: bundled/user skills assigned per role or stage, copied into each run's `ctx/skills/`.
- [[Map - Roles]]: agent system prompts and user prompts.
- [[Map - CLI]]: the `koi` command and setup helpers.
- [[Map - Tests]]: test fixtures and one row per test file.
- [[Map - Issues]]: issue tracker providers (GitHub, Gitea, GitLab).
- [[Decisions]]: product decisions with dates and ticket ids.
- [[Log]]: merged tickets, newest first.

## Other modules
| path | purpose |
| --- | --- |
| `install.sh` | POSIX `sh` installer (also `curl … | sh`): picks uv, pipx or a `~/.koi/venv` fallback, writes `~/.koi/state/install.json`, runs `koi image build` and `koi doctor`; idempotent, no sudo |
| `src/koi/supervisor.py` | one `koi up` loop over many projects with a shared agent limit and one usage check; self-update restart gated by import check + `smoke_check` (T-061, [[Map - Engine]]) |
| `src/koi/lifecycle.py` | `koi update` / `koi uninstall`: `~/.koi/state/install.json`, source/tag choice, uninstall plan (`Step`s), image rebuild on `koi.code` label change; used by the supervisor's self-update |
| `src/koi/service.py` | start koi at login with a systemd user unit (Linux) |
| `src/koi/telegram.py` | Telegram commands polled inside the engine loop |
| `src/koi/web/` | web UI server and static assets (`server.py`, `static/`); the Runs tab shows a multi-agent overhead panel (last 7 days) from `GET /api/projects/<n>/overhead`, hidden without data (T-237, tests `tests/test_overhead_ui.py`); main page **Test sweeps** panel from `GET /api/sweeps` (latest sweep per project/branch, flaky names, duration trend; hidden when none; T-169, [[T-169]], tests `tests/test_dashboard_sweeps.py`); the main page's **Needs you** panel lists open human actions and resolves them via `POST /api/actions/<ticket>/<id>/resolve` (T-105, [[Map - Engine]]); all times use one format from the browser locale (`fmtTime`/`relTime`/`relEl` in index.html; feeds relative with the absolute time on hover; T-113, tests in `tests/test_dashboard_time.py`); the top bar shows the size of `~/.koi` from `overview().disk`, walked at most every 10 min (T-049); board cards show one role tag from `server.role_tag` (run `role · model`, else the column's next role via `engine.role_for`), Done is collapsed to a link, columns min 150px (T-114, tests in `tests/test_web_role_tag.py`); board columns sort by priority and the drawer shows the priority tag (T-045); ticket detail has `blocked` (reason/questions/return_to), and its parts (shares, handoffs, runs, conflicts) degrade to empty plus a `warnings` list instead of a 500 when the repo is not visible (T-122); the drawer shows a "Needs your decision" panel answered via retry note; History tab: `/history`, `/commits/<sha>` read git when the repo is visible (a git error falls back too), else the supervisor's `history.json` snapshot (T-047, T-063, [[Map - Engine]]); Settings tab edits global/project settings through `koi.settings` (T-072, [[Map - CLI]]); the Settings tab's **Skills** section lists skills and sets each role's list, machine-wide or per project (`GET /api/skills`, `/api/projects/<n>/skills`; `POST /api/skills/roles`, one role per call; T-245, [[Map - Skills]], tests `tests/test_web_skills.py`); Workflow tab (T-092): stage editor + role prompt editor over `/api/projects/<n>/workflow` and `/roles/NAME[/reset|/diff]` (POST or PUT, token; shares `ops.workflow_removal`/`workflow_move` with the CLI); the run drawer lists `out/shots/` images (png/jpg/webp, max 20, plain names, no symlinks) via `GET .../runs/<id>/shots` and `/shots/<file>` (T-184, tests in `tests/test_web_shots.py`); subscription projects label costs "API-equivalent (included in your plan)" via `billing_mode` in the project summary (T-115, tests in `tests/test_web_billing.py`); a 403 on POST makes the page re-read its token from `/` and retry once (T-044); optional second LAN listener (`KOI_LAN_PORT`/`KOI_LAN_HOSTS`, `LanConfig`) always needs a `koi_device` cookie (`devices.py`), exact Host list from `lan.py`, `/pair` + `POST /api/pair` rate-limited, `/api/devices*` local-port only, tests `tests/test_web_lan.py` (T-161, [[T-161]]) ([[Decisions]], [[Log]]) |
| `src/koi/human_actions.py` | pure helpers for `human_actions` from result.json (normalize, merge, resolve); stored in ticket front matter; engine `_record_human_actions` + done gate (`return_to: done`), `koi actions`, `GET /api/actions` (T-104, [[Map - Engine]]); `check_setting`/`apply` write an action's `setting` via `koi.settings` only from `koi actions apply` and `POST /api/actions/<t>/<id>/apply` (T-106, [[Map - CLI]]) |
| `src/koi/dashboard.py` | runs the dashboard in Docker for `koi dash` (also started by `koi up`) |
| `src/koi/paths.py` | every path under `~/.koi`/`KOI_HOME` (config/, projects/<n>/, state/); the only module that reads KOI_HOME |
| `src/koi/migrate.py` | one-time move of the old flat `~/.koi` layout to config/ projects/ state/ (safety checks, backup tarball, shared secrets.env, runs.workdir rewrite); writes `~/.koi/README.md`; `leftovers()` for `koi doctor`; hooked in `cli.main` for every command except `down` and `doctor` |
| `src/koi/projects.py` | creating and registering projects (`config/projects/<n>.yaml`, `<n>.env`, shared `config/secrets.env`, mode 600); union setup for CHANGELOG.md |
| `src/koi/overhead.py` | multi-agent overhead report, no AI: cost and tokens per ticket and role, split vs unsplit tickets, overlapping runs, cache re-read share; used by `koi cost --overhead`, `koi models` and the dashboard panel (T-236, T-237, [[Map - CLI]]) |
| `src/koi/transcript.py` | turns a run's `stream.jsonl` into a short readable transcript |
| `src/koi/prompt.py` | interactive ask/confirm helpers, used only in a TTY |
