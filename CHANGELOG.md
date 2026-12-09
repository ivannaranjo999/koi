# Changelog

## Unreleased
- Dashboard Release tab lists unreleased tickets and the last tag, with a Release button; `self_update` follows releases when work and release branches differ; README "Upgrading" section (T-027).
- Commits made by agents are authored by plain `koi` for every role (no role suffix), and Claude Code's `Co-Authored-By: Claude` trailer is switched off via `--settings` in each run's `ctx/run.sh` (T-024).
- Tester checks GitHub CI parity: new `scripts/ci_check.py` clones the committed branch, builds a fresh venv per Python, installs `.[dev]` and runs the workflow's pytest command with a scrubbed env; dirty trees fail (T-021).
- Dashboard: the kanban board fits the window and a column with many tickets scrolls inside itself (headers stay visible, horizontal scroll kept); switching tabs now hides the board and keeps scroll positions across refreshes (T-020).
- Dashboard: a 1-5 priority selector replaces the idea box's urgent checkbox (API `priority`, validated; legacy `urgent` = 1), board cards show priority, and the ticket drawer can change it for backlog/planned tickets (T-019).
- Complexity ratings account for risk: the planner marks infrastructure/security work `risk: sensitive` (at least the medium model for every role), a replan keeps the escalated tier, and `koi status` and the dashboard show complexity and risk (T-036).

- Just-in-time planning: `limits.plan_ahead` (default 1) caps planned-but-not-started tickets per project, so the planner no longer plans the whole backlog at once; the rest show as "waiting to be planned" in status and on the dashboard; re-plans are exempt.
- Add `install.sh` (also `curl -fsSL …/install.sh | sh`): checks Python 3.11+/git/Docker, installs the latest release with uv, pipx or a private venv, writes `~/.koi/install.json`, builds the agent image and runs `koi doctor`; idempotent, no sudo. README gets an Install section and a shorter Quick start.
- Add `koi update [--version X]` (latest semver tag, else `main`, with the method recorded in `~/.koi/install.json`; rebuilds only images whose `koi.code` label changed, restarts a running koi with the new binary; also used by `git.self_update`) and `koi uninstall [--purge] [--dry-run]` (containers, images, service, tool, `~/.local/bin/koi`; keeps `~/.koi` unless confirmed or `--purge`; never deletes outside `~/.koi`). The agent image now carries a `koi.code` label; a test proves the package runs without the git checkout.
- koi's own project brain (`Brief`, `Map`, area maps, `Decisions`, `Log`): agents read a few short notes instead of exploring the repository.
- A ticket's staged brain notes are copied into `ctx/brain-staged/` of every later run of that ticket (reviewer, tester, re-runs), so the reviewer can check them; the reviewer no longer looks for notes in its own `out/brain/`.
- Add `koi release [--version X.Y.Z]` (and Telegram `/release`) plus automatic releases (`git.release: auto`, on idle or every `git.release_every` merged tickets): merge release-branch hotfixes back into the work branch, pick the version from `## Unreleased` (BREAKING/feature/fix, first `0.1.0`), bump `pyproject.toml`/`package.json`(+lock)/`Cargo.toml`, roll the changelog, commit `Release vX.Y.Z`, verify, fast-forward the release branch, annotated tag, one atomic push (never forced).
- Fewer CHANGELOG.md merge conflicts: `.gitattributes` with `CHANGELOG.md merge=union` (also added by `koi init`/`koi project add`/`new`), the coordinator auto-resolves conflicts that touch only changelog/union files, and other merge conflicts no longer count as bounces (own `conflicts` counter, `limits.max_conflict_retries`, default 3, then `needs_human`).
- `koi cost` shows average tokens per run with and without the project brain, per role (runs record whether `Brief.md` was in context; older databases are migrated automatically).
- Brain-first role prompts: all roles read `ctx/brain/` first and follow the note rules; the planner records decisions and sets `brain_areas` (result or split-ticket front matter, sanitised); the reviewer checks map updates; a project without `Brief.md` gets a "Build the project brain" first ticket.
- Project brain: short Obsidian-readable notes (`Brief`, `Map`, `Map - <Area>`, `Decisions`, `Log`) at `brain.path` or `~/.koi/<project>/brain/`; koi copies the relevant ones into each run's `ctx/brain/`, validates and stages what agents write to `out/brain/`, and applies it (plus a `Log.md` line) only after the ticket merges or is marked done. New `brain:` config section.
- Work branch model: `git.work_branch` (default `dev` for new projects) is where agents branch from and auto-merge lands; `git.release_branch` (default `main`) stays untouched. A missing work branch is created from the release branch (pushed if there is a remote). `base_branch` still works (one branch for both). New keys `git.release` and `git.release_every` (used by the release step later).
- Identical agent runs everywhere: both runners pass `--setting-sources project`, the local runner uses an empty per-run HOME (so it needs `CLAUDE_CODE_OAUTH_TOKEN` like Docker), the agent image pins Claude Code via `CLAUDE_CODE_VERSION`, and `koi doctor` shows the Claude Code version.
- Build sequences: the planner may set `build_roles: [programmer, uiux]` (or a split ticket `then: [uiux]`); the coding roles run in order on the same branch before review, so uiux work is also done while building. Bounce logs name the actual role.
- Web: SVG koi logo (inline, same drawing as `favicon.svg`) instead of the fish emoji in the header and on run cards.
- Interactive mode: `koi idea/goal`, `show`, `retry`, `done`, `move`, `logs`, `project new/add` ask for missing arguments in a terminal (shared helpers in `koi/prompt.py`); never when stdin is not a TTY or with the new global `--no-input`. Cancelling (Ctrl+C/Ctrl+D, also in `koi init`) now exits 130 instead of 1. `koi project add` without a path still uses the current folder when not asking.
- `koi init` / `koi project add` ask short questions in a terminal (name, auto-merge, test command and main branch detected from the repo, runner), accept `--yes`/`--branch`/`--runner`/`--verify`, then run the doctor checks and print a tailored numbered NEXT STEPS list (`koi project new` prints it too).
- `koi service install|uninstall|status`: start koi at login with a systemd user unit running `koi up` (Linux); re-running `install` restarts an active service so a new PATH applies; documented in the README.
- Tests: hermetic environment (temp HOME, no global git config, fixed git identity, no `KOI_HOME`) and `setuptools>=77` (needed for the SPDX `license` field), TZ=UTC, time-independent usage tests, and a CI workflow that prints versions and failure summaries.
- Survive reboots: a run whose process or container vanished without `exit_code` or `result.json` is now `interrupted` (outcome `host_restart`): work kept, no attempt counted, no model escalation, no pause. Three in a row count as a failure. The local runner no longer mistakes a reused pid for a live run.
- Fix: after a self-update koi no longer mistakes its own process for an already running koi and exits.
- Overlap-aware scheduling: tickets may list `touches` (files or globs); a fresh ticket waits while an in-flight ticket touches the same files. Branches that stop merging cleanly onto the base go back to `in_progress` for a rebase.
- Telegram commands: `/status`, `/goal`, `/show`, `/retry`, `/done`, `/pause`, `/resume`, `/cost`, `/usage`, `/stop`, polled inside the engine loop (see README, Telegram).
- Multi-project supervisor: one `koi up` runs every project with a shared agent limit and one usage check.
- Web dashboard in Docker (`koi dash`, http://localhost:7777): ideas, new projects, live agents and transcripts, boards, usage meters, costs, idle and blocked states.
- Auto-merge (`git.auto_merge`): merge onto the latest base, run `git.verify_command`, push, delete the branch. Conflicts and failures go back to the programmer.
- Self-update (`git.self_update`): after merging its own code, koi checks the import and restarts itself.
- Model routing: the planner rates complexity (small/medium/large → haiku/sonnet/opus), and each failure steps up a tier.
- Autonomy: questions and stuck tickets go back to the planner (product owner) before a human. `human_only` is for money, security, legal and irreversible actions.
- Documentation is part of every ticket: roles require README, docs and CHANGELOG updates, and the reviewer enforces it.
- `koi project list|new|add`, `koi idea`, `koi init --auto-merge --verify`.
- Failed pushes are retried. `/usage` is read with the normal login (fixes "usage unknown" with `CLAUDE_CODE_OAUTH_TOKEN`).

## 0.1.0 (2026-12-08)

- First version: board, coordinator, budgets (subscription via `/usage`, API caps), Docker and local runners, role prompts, CLI. Then CI (T-001), `koi doctor` (T-002) and the `ops` refactor (T-007), built by koi itself.
