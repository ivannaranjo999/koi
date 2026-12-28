# koi — notes for agents working on this repo

koi is a Python 3.11+ package (`src/koi`) that coordinates Claude Code agents. Read `DESIGN.md` for the why.

## Setup and tests

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q
```

Inside the koi agent container, `pytest` and `PyYAML` are preinstalled. There, `pip install -e . --break-system-packages` (or `python3 -m pytest` with `PYTHONPATH=src`) is enough.

`python3 scripts/ci_check.py` (thin wrapper of `koi system ci-check`, `src/koi/ci_parity.py`) reproduces the GitHub CI job (clean clone of committed HEAD, fresh venv, `pip install -e '.[dev]'`, scrubbed env, pytest command read from `.github/workflows/`). koi does not run it by itself: a merge runs `commands.verify`. Agents run only the tests related to their change and do not run it.

Tests run hermetically (tmp HOME, no global git config, TZ=UTC) through the autouse fixture in `tests/conftest.py`, so new tests must not rely on the developer machine.

The related tests must pass before you finish (koi runs the verify command, the full suite, when it merges). Add tests for every change. `tests/test_engine.py` and `tests/engine_helpers.py` (`make_engine`, `happy_agent`) show how to drive the engine with `FakeRunner`; the engine tests are split by topic in `tests/test_engine_*.py`. `Engine.tick()` / `Engine.schedule()` run a one-project `Supervisor` (`Supervisor.solo`), so tests exercise the real `koi up` loop; there is no other loop (`tests/test_one_loop.py`). The `cfg` fixture uses the `default` workflow (builder, reviewer); only a test about a planning stage of your own sets `cfg.workflow = planner_roles()`, or `own_planner(cfg)` when the planner runs (`tests/workflows.py`). No test may call the real `claude` CLI, Docker or the network.

## Layout

- `src/koi/engine.py`: coordinator state machine and scheduler. This is the only code that changes ticket status.
- `src/koi/engine_parts/`: mixins of Engine, one per area (`common.py` shared helpers, `housekeeping.py`, `idle.py`); engine.py stays the hub and re-exports every name. Module table and the ~400-line guideline: `docs/architecture.md`.
- `src/koi/board.py`: markdown tickets with YAML front matter.
- `src/koi/ticket_ids.py`: how a ticket id is written (`T-7`; tickets of older boards keep `T-007`) and sorted (`sort_key`, by number). `Board.resolve` turns what a person or an agent typed into the id the ticket really has; never build an id by hand or sort ids as text.
- `src/koi/person_stop.py`: when a person's status change (`human_status`, set by `ops.set_status`) must stop the ticket's work, and what the answer says; `engine_parts/person_stops.py` stops it. New ways to end a ticket go through `ops.set_status`.
- `src/koi/run_control.py`: Restart of one running agent (request `restart_run` of the dashboard); Stop is pausing the ticket. Both end the agent through `Engine.stop_unless_ended`, which keeps the result of a run that just finished. The buttons are `runButtons` in `static/js/runcontrol.js`.
- `src/koi/dropped.py`: rules of dropped tickets (status `dropped`: blockers, open parts, refusals, sentences); `drop_ops.py` = drop, undrop, go on without (CLI and dashboard); `engine_parts/drops.py` keeps the branch as a tag. `board.CLOSED` = done and dropped: use it for "nobody works on it any more".
- `src/koi/needs.py`: the one list of what waits for a person (held tickets, gates, actions, failed deploys and tool updates, data, proposed house rules), each with its command. `koi todo`, `koi status`, the digest, Telegram and the dashboard all use it; add a new kind there only. `commands/todo_list.py` prints it.
- `src/koi/split_groups.py`: split ideas as groups (parts, `n of m done`, order, which part waits for a person): the one source of the board's Split column (`static/js/groups.js`), the SPLIT rows of `koi status`, the split state of the `koi show` card, the sentence of the dashboard's ticket view and the text of `Board.split_summary`; every wording of the progress is built there.
- `src/koi/need_impact.py`: what a Needs you item blocks (`Impact`: tickets, split parents, next release) from the board and the last release check, no git; `needs.items` sorts by it and `web/api_needs.py` puts it on the dashboard rows.
- `src/koi/broken_tickets.py`: ticket files koi cannot use (no header or id, wrong id, second file for a number) and their fix.
- `src/koi/times.py`: times inside sentences: the UTC token the dashboard localizes (`core.js` has the same pattern) and the host timezone. Owns the weekday-and-time format of sentences and the token rule (date formats such as `textfmt.when` stay where they are): stored or dashboard text keeps the token (`raw=True`), CLI and Telegram text goes through `times.localize`.
- `src/koi/outage.py`: tells an outage of a tool's AI service from a ticket's own failure and holds that tool for a growing time; `engine_parts/gate.py` acts on it (`_service_outage`, `_waits_for_service`).
- `src/koi/limit_reasons.py`: the wording of every limit a ticket waits for and `summary`, the one choice of the main limit; `unstarted.py` explains candidates that did not start.
- `src/koi/glance.py`: the short words, window states and bars of `docs/glance.md` (the approved look), one source for every surface; a new queue code or speed cause needs a word there and on that page. `textfmt.symbols()` says whether symbols may be printed.
- `src/koi/push_text.py`: the one-line Telegram messages koi sends by itself, one function per kind; a call passes the text as `notify(..., short=)`, the event log and the console keep the whole message.
- `src/koi/quiet_events.py`: writes a repeated event only when its key changed or an hour passed; use it for a message that is evaluated every tick. `idea_skips.py` = the one line per pass for ideas koi did not file, and their count in the digest.
- `src/koi/house_rules.py`: the project's house rules (`projects/<n>/house-rules.md`): parse, change, the copy for each run (`ctx/house-rules.md`) and the names a review may report. `commands/rule_cmd.py` is `koi rule`.
- `src/koi/rule_proposals.py`: house rules agents propose (`house_rules_proposed` in result.json), one state key each; accept adds the rule through `house_rules.add`. `commands/rules_todo.py` handles the `RULES` rows of `koi todo`.
- `src/koi/kai/opening.py`: start kAI and wait for its session (shared by `koi chat`, `koi init` and the dashboard); `kai/requests.py` starts it for the dashboard in a thread and opens the setup chat of a new project; `kai/setup.py` writes its prompt (`setup_prompt.md` + `setup_repo.md` or `setup_idea.md`).
- `src/koi/skill_users.py`: who really gets each skill (role lists, stage overrides and the workflow, through the engine's `role_for` and `run_stage`), the one source of `koi skill ls` (with the design guide of `ui_work.py`) and of the doctor's hint for unused skills; `skill_runs.py` saves what a run got and opened, `skill_github.py` reads a skill on GitHub (never runs it), `skills_add.py` shows it and asks.
- `src/koi/views/ticket_card.py`: the `koi show` card and `state`, the one answer to what a ticket does now; `views/why.py` = `koi why T-x|usage`, `views/ticket.py` = `koi show --full`.
- `src/koi/views/chat.py`: Telegram's `/status` and `/usage` in short lines (`ops.status_text` and `ops.usage_text` call it) and the header and list helpers `digest.render` shares.
- `src/koi/ticket_times.py`: where a ticket's time went: runs, merges and the waits between them as steps, with the sums; the one source of the TIME table of `koi show --full` and the bars in the ticket view (`static/js/tickettimes.js`).
- `src/koi/queue_places.py`: the one reading of the saved queue snapshot (what runs, is next, waits) behind `koi status`, `koi ls` and `koi ls --json`; the snapshot is their only source for what runs.
- `src/koi/views/notes.py`: the symbol, short word and stage of each ticket for `koi status` and `koi ls` (`koi ls --json` keeps the sentences of `_queue_notes`); `views/usage.py` draws the usage bars of both `koi usage` and `koi status`; `views/events.py` picks and words the events of RECENT (`koi logs --events` shows all).
- `src/koi/feed.py`: a run as plain sentences with its phase, read from `stream.jsonl` without AI, the one source of `koi logs` and the dashboard's live view (`static/js/runfeed.js`); `feed_words.py` words one tool call, `feed_shell.py` tells what a shell command is about, `feed_copilot.py` and `feed_gemini.py` read the events of the Copilot and the Gemini CLI. `transcript.py` = the raw view.
- `src/koi/role_shell.py`: the shell rules and the prompt line of roles without the whole shell, and why some commands are left out. After a change run `PYTHONPATH=src python3 scripts/shell_rules_check.py`: it asks the installed `claude` CLI with a local fake API (no login, no cost); its table is `tests/shell_rule_cases.py`. `refusals.py` = how a refused call is told from a failed one, and its sentence.
- `src/koi/run_signals.py`: what a run did so far (changed files, test history, turns and context) and every text about it, from a `Feed`, no AI and no git; `run_feed` sends it as `signals`, `static/js/runfeed.js` only draws it.
- `src/koi/run_redact.py`: hides secrets in text of a run that koi copies to the board or the next agent (known values, and what looks like an env dump).
- `src/koi/run_recovery.py`: runs cut by a kill of koi, while starting (no `handle` yet) or while their result was processed (`run_finishing:<run id>`); steps that must not happen twice go through `Engine._once`. `end_interrupted` is the one ending (row, log, event, notice) of a run that was cut off or stopped by a person, `finished_event` the one event of a run that ended by itself.
- `src/koi/run_load.py`: CPU and memory of the running agent containers: `LoadScan` asks Docker (`containers.stats`) on a thread of the supervisor and fills `run_load` of state.json, `text` words it for the run view.
- `src/koi/run_warnings.py`: signs that a running agent loops or hangs (rules and their sentences, no AI); `engine_parts/run_watch.py` looks every 30 s, saves them in the state key `run_warnings` and notifies once per run and code. `run_feed` and `koi status` only read that key; the short words are in `glance.RUN_WARNINGS`.
- `src/koi/run_folders.py`: how long run folders stay (daily job `run_cleanup`, `runs.keep_days`); `streamfile.py` = the one way to read a finished run's `stream.jsonl` (it may be `stream.jsonl.gz`).
- `src/koi/finished_branches.py`: branches finished tickets left (a step of `home_cleanup`) and their list in `koi doctor`; every push of a ticket branch calls `note_pushed`, because koi deletes on the remote only what it pushed. `gitclean.py` = the git steps.
- `src/koi/home_cleanup.py`, `src/koi/home_backup.py`: the daily jobs `home_cleanup` (Docker leftovers, databases, koi.log, `home_max_gb`) and `backup` (archives in `state/backups`; secrets only with `backup_secrets`, and kAI must never see that folder). Machine-wide steps run under `upkeep_lock.hold`.
- `src/koi/ops.py`: operator actions shared by CLI, Telegram, dashboard and engine; texts and brain steps in `ops_status.py`, `ops_cost.py`, `ops_brain.py` (re-exported).
- `src/koi/settings.py`: settings for `koi config`, re-exports `settings_*.py`; add a setting in `settings_sections.py`.
- `src/koi/config.py`: project config, re-exports `config_*.py` (sections and defaults in `config_sections.py`, secrets in `config_secrets.py`).
- `src/koi/supervisor.py`: the one `koi up` loop; mixins in `supervisor_parts/`.
- `src/koi/speed.py`: the gate and speed sentences (why koi runs fewer agents), re-exported by `ops.py`.
- `src/koi/first_tool.py`: which AI tool a new project gets (flag, question, `new_project_tool`, detection); `koi init` and `koi project new|add` call `resolve` before anything is created.
- `src/koi/tool_offer.py`: the same choice for the dashboard: the supervisor looks for the tools on a thread and writes `ai_tools` to state.json, the dashboard offers and checks them, the request file carries the answer (`static/js/toolpick.js` draws both forms). `commands/first_tool_cmd.py` is `koi system tool`, run by install.sh.
- `src/koi/local_probe.py`: `koi doctor` checks of the `local-ai` server; `checks` is quick (the hourly health scan runs it), `prompt_checks` loads the model (only `koi doctor`).
- `src/koi/tool_update.py`: the weekly `tool_update` job (newest agent CLIs in the agent image); `tool_smoke.py` checks the new image, `tool_versions.py` knows packages, pins and the npm registry.
- `src/koi/image_refresh.py`: the `image_refresh` job of a usage pause (no AI): rebuilds the agent image when its base has an update, and builds the next `tool_update` ahead; it never puts new tool versions in use. `package_cache.py` = pip and npm downloads the runs of a project share (both runners, `runner.package_cache_gb`).
- `src/koi/archscan.py`: hints for an architecture review without AI (`changed`, `growing`, `twins`, `report`), read from git at a revision; `archtwins.py` compares the functions and holds the thresholds.
- `src/koi/arch_review.py`: the weekly architecture review (pure: due, skips, its own stage, the one cleanup ticket); `engine_parts/architecture.py` files it and acts on the result. The ticket has `review: architecture` and runs the role `architect` while it is in the first stage.
- `src/koi/ui_work.py`: which tickets are design work (`is_design`: the role `uiux`, or `design: true` from the coding agent's result.json; the one rule of `when: design` gates) or change a user interface (`is_ui`: design work, `touches`, clear words) and the design guide their coding runs get in the prompt (`skills.design_guide`); the text is `src/koi/skills/frontend-design/SKILL.md`, kept unchanged from upstream (`NOTICE`), or the user's skill of that name.
- `src/koi/remote_data.py`: state, folders and swap of the copies of `data.remote`; `remote_data_jobs.py` shows them as jobs and Needs you rows, `engine_parts/remote_fetch.py` runs the fetches on the host, `mounts.for_run` gives each run its own copy.
- `src/koi/relogin.py`: a paired phone signs in again with a short code (requests, codes, the one sentence that shows them, `Teller` for Telegram); only the dashboard writes its file. `web/phone_login.py` = the LAN endpoints without a login and the cookie; `devices.py` = pairing codes and tokens.
- `src/koi/release_recover.py`: the record of a release while it is published (`release_publishing`) and what git says became of it; every tag koi publishes goes through `Engine._publish_release` under the release lock, and code that reads tags to act on them calls `Engine.settle_release` first.
- `src/koi/store.py`: SQLite (runs, costs, events, state).
- `src/koi/escalation.py`: the words for why a run was escalated, the run a retry starts from and opus runs by cause; `engine_parts/models.py` decides the tier.
- `src/koi/build_compare.py`: medium builds started on the medium against the strongest tier, by the cost of the whole ticket, for `koi models`; it builds the result sentence and changes no setting. Reverts, later bugs and what counts as merged come from `damage_report.late` and `merged_ids`.
- `src/koi/fix_rounds.py`: a review with only small findings (`finding_kinds` of the reviewer, ticket meta `fix_round`) sends the next build run to the medium tier once: which kinds are small, when it applies and the reason `small fix: …`; `ModelsMixin._model_plan` is the only caller that decides.
- `src/koi/budget.py`, `src/koi/usage.py`: subscription (`claude -p "/usage"`) and API budgets; `pacing.py` = where a paced window pauses and goes on again (`PaceHold`).
- `src/koi/verify_env.py`: the fixed variables in front of `commands.verify` (`PYTHONPATH=src pytest`) for agent runs: reads them, leaves out koi's own names and secrets, words the prompt sentence; `runners.write_script` exports them in `ctx/run.sh`.
- `src/koi/runners/`: `docker.py`, `local.py`. Both run `ctx/run.sh`, generated by `runners/__init__.py`. `containers.py` owns container names, ownership labels and leftovers; `Engine.stop_background` ends command containers on stop and self-restart.
- `src/koi/paths.py`: every path under `~/.koi` (`KOI_HOME`): `config/`, `projects/<n>/`, `state/`. No other module builds these paths.
- `src/koi/home_layout.py`: `~/.koi/README.md` and the items at the top of `~/.koi` that `koi doctor` calls unknown.
- `src/koi/web/`: `server.py` = HTTP handler, routing and `serve` only; it has only the endpoints the page uses (`tests/test_web_routes.py`), everything else is a `koi` command; `api_*.py` = one module per area (`api_board`, `api_home`, `api_activity`, `api_proof` read views; `api_actions` POST actions; `api_gates` gates, held tickets, deploys; `api_data` data for agents; `api_drop` drop and undrop; `api_closed` order and pages of the Done column (done and dropped, `static/js/donecol.js`); `api_kai` kAI's state and terminal), shared helpers in `common.py`; new modules never import `server.py` and call `common.load_project` at call time; `assets.py` = bundles. Each at most 400 lines.
- `src/koi/web/api_pond.py`: `GET /api/pond`, the Pond page (`static/js/pond.js`): one row per running agent of all projects, only from the queue snapshots; parsed stream facts are cached by size and time.
- `src/koi/web/assets.py`: serves `/koi.css` as one bundle of `src/koi/web/static/css/*.css` (`CSS_PARTS`: fonts, tokens, base, components, glance, views, then one file per view, last `press.css` for every press effect; in that order, each at most 400 lines; edit those, not a single koi.css), and `/app.js` as one bundle of `static/js/*.js` (`JS_PARTS`: core first, then `glance.js` (usage bar, wait word, short agent line, focus keeper) and `markdown.js` (the markdown reader: `mdView` for a document, `mdInline` for one text; agent text with marks goes through them, never `innerHTML`), `barsheet.js` (phones: moves the rarely used bar controls into the ⋯ sheet, layout in `css/phonebar.css`), one file per view, main last; same global scope in that order, no modules).
- `src/koi/web/static/js/`: the dashboard script split by view (`index.html` keeps only markup, the theme script and the token line), each at most 400 lines.
- `src/koi/gitops.py`: git work on the host repo, the module callers import; `gitcore.py` (run git, refs), `gitworkspace.py` (scratch repo of a run), `gitremote.py` (fetch, push, PRs), `gitmerge.py` (merges). Agents never push.
- `src/koi/brain.py`: the project brain (markdown notes): assemble into `ctx/brain/`, validate, stage per ticket, apply after merge. Pure functions, no AI. Note rules in `brain_rules.py`, append-only notes in `brain_log.py`; `brainsplit.py` splits long notes (reading in `brainparse.py`).
- `src/koi/brainmaint.py`: brain checks and fixes without AI; `brainpaths.py` finds a moved file's new path in git, `mdcode.py` strips code from markdown.
- `src/koi/roles/*.md`: agent system prompts. They are stable text, so keep them free of variable data (for prompt caching).
- `src/koi/cli.py`: the `koi` command: `main`, shared helpers (`_cfg`, `_pid_alive`, ...) and re-exports of the moved `cmd_*`.
- `src/koi/commands/`: the command handlers by group (`daemon`, `tickets`, `reports`, `maintenance`, `config_cmd`, `role_cmd`, `rule_cmd`, `workflow_cmd`) plus `parser.py` (the argparse tree), at most 400 lines each. They call the helpers that stay in cli.py as `cli._pid_alive()` (looked up at call time, so tests can patch `koi.cli`).
- `docs/`: user docs, one page per area; README stays short.

## Conventions

- Keep runtime dependencies minimal (currently only PyYAML). Prefer the standard library.
- The coordinator is plain code. Calling an AI from the coordinator needs a strong reason and must use a cheap model.
- Never log or print secrets. Secrets come only from the environment or koi's `.env` files (`~/.koi/config/secrets.env`, `~/.koi/config/projects/<n>.env`).
- Commit messages start with the ticket id, e.g. `T-012: add Telegram commands`.
- Terminal output follows `docs/glance.md` (see "For contributors" there); `tests/test_glance_output.py` guards it.
