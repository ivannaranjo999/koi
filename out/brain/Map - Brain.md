---
tags: [koi, brain, map]
updated: 2026-12-12
---
# Project brain

Short markdown notes per project (`Brief`, `Map`, `Map - <Area>`, `Decisions`, `Log`) that agents read first instead of exploring. Stored at `brain.path` or `~/.koi/<project>/brain/`. Back to [[Map]]; engine side in [[Map - Engine]], prompt rules in [[Map - Roles]].

## Files
| path | purpose |
| --- | --- |
| `src/koi/brain.py` | pure functions: `valid_name`, `assemble` (also writes `Decisions (tail).md`, last 20 lines), `check_note` (also rejects link-less notes), `size_warning`, `broken_links`, `validate`, `stage` (returns staged, problems, unstaged; empty note or `.md.delete` un-stages), `copy_staged`, `apply` (append-only notes are appended with dedup), `roll_over`, `record_merge`, `record_note` (plain Log line), `after_merge`, `settle` (stale-safe apply/discard for done-via-parts or dropped tickets; any other status raises ValueError, folder kept) |
| `src/koi/engine.py` | hooks: `start_run` assembles `ctx/brain/` and copies staged notes; `finish_run` calls `stage_brain` (emits `brain_not_updated` for programmer/uiux runs that staged nothing); `apply_brain` after merges |
| `src/koi/ops.py` | `settled_pending`, `settle_brain` (like `apply_brain`, plus `brain_skipped`) and `apply_brain` (logs `brain_applied`, then `brain_warning` for broken links or notes over 80% of the line limit) and `mark_done` for a manual done (applies the brain before setting `done`, so the engine settle cannot race it) |
| `src/koi/config.py` | `BrainConfig` (`brain:` section, incl. `append_only`) and the `brain_dir` / `brain_pending_dir` paths |
| `src/koi/brainmaint.py` | brain maintenance without AI: `check` reports, `fix` only appends rows for unlisted files to `## Unlisted files`, `attention` writes `brain-attention.md` (run from `brain_housekeeping`) |
| `src/koi/skeleton.py` | stdlib outlines of source per area: `outline_python` (ast), `outline_js` (regex), `build`, `refresh` (hash-gated rewrite, deletes vanished areas); wired in by [[T-172]] |

## Status and gotchas
- 2026-12-12 ([[T-237]]): `Engine.weekly_overhead` (called from `brain_housekeeping`, state `overhead_weekly_at`) prepends one `Weekly overhead:` Log line per 7 days from `overhead.weekly_line`; dashboard Runs tab panel via `GET /api/projects/<n>/overhead` (tests `tests/test_overhead_ui.py`). See [[Map - Engine]].
- 2026-12-11 ([[T-204]]): engine `_settle_brain_pending` (each loop, also supervisor) and `_close_split_parents` call `ops.settle_brain`; `ops.settled_pending` lists done/dropped tickets with a folder; `koi doctor` check `brain pending notes`. [[T-203]]: `brain.settle` never overwrites a live whole-file note.
- 2026-12-11 ([[T-172]]): `Engine.brain_housekeeping` (paused ticks and after `apply_brain`; 10 min throttle, state `brain_maint_at`/`brain_maint_sha`) runs `brainmaint.fix`/`check`, `skeleton.refresh` into `<project dir>/skeleton/`, writes `brain-attention.md`; `koi brain maintain` forces it. `brain.skeleton` setting. Tests: `tests/test_brain_idle.py`.
- 2026-12-11 ([[T-171]]): added `skeleton.py`, notes tagged `skeleton` with `source_hash` frontmatter.
- 2026-12-09 ([[T-064]]): `Decisions.md`/`Log.md` (`brain.append_only`) are never replaced; agents write only new lines, apply appends without duplicates. Event `brain_unstaged`.
- 2026-12-09 ([[T-040]]): every note except `Log*` and `Decisions` needs a wikilink (double square brackets) or it is rejected. After apply, `brain_warning` lists broken links (ticket ids ignored) and notes near the limit; warnings never block.
- 2026-12-08 (T-041): a ticket's staged notes are copied to `ctx/brain-staged/` of every later run of that ticket, so reviewers and testers can see them. A copy error removes the partial set.
- Flow: a successful run's `out/brain/` is validated and staged to `brain-pending/<ticket>/`; notes are applied only after the ticket merges or is marked done, so parallel branches never see each other's unmerged notes.
- `Log.md` gets one line per merge (date, ticket id as a wikilink, title); older months roll into `Log YYYY-MM.md`.
- Limits: 60 lines per note, 24000 bytes of area maps per run; no secret-looking text (Anthropic and GitHub key prefixes, token assignments, private key blocks); names are fixed, never paths.
- Brain problems never stop a run or block a merge; they become `brain_error` / `brain_rejected` events.

## Unlisted files
| path | purpose |
| --- | --- |
| `src/koi/conflicts.py` | cheap merge-conflict resolution at merge time, no AI: union files (CHANGELOG.md) keep both sides, then the automatic rules (`apply_rules`); used by the engine merge via `gitops.merge_keep_conflict` |
| `src/koi/depgraph.py` | ticket dependency graph and critical path (pure functions, no I/O) |
| `src/koi/fallback.py` | fallback tool eligibility as a pure decision; the engine does not call it yet (T-176) |
| `src/koi/mcp.py` | MCP registry: server definitions from `mcp.servers`, stage assignment and `--mcp-config` generation (pure) |
| `src/koi/mcp_cli.py` | `koi mcp`: manage the MCP server registry from the terminal; secret values go only to `secrets.env` (T-192) |
| `src/koi/jobs.py` | idle jobs that cost no AI tokens; `run_due` starts at most one due job per project and never while a run is active there |
