# Architecture: the engine modules

`src/koi/engine.py` is the hub: `class Engine` with `__init__`, `tick`, state and shutdown, `role_for`/`_stage`/`_decide`, and `retry`. Everything else lives in mixins under `src/koi/engine_parts/` (they never import `koi.engine`; shared helpers are in `common.py`). Guideline: about 400 lines per hand-written source file (`engine.py` at most 500; `tests/test_layout_engine.py` checks both). `tests/test_file_sizes.py` fails when any tracked file of koi is over the default `code.max_file_lines` (test files: twice that).

Import each name from the module that defines it, in code and in tests (`gitmerge.publish_merge`, not through `gitops`). No module only passes a name on; `tests/test_no_pass_through.py` fails on an import a module does not use itself. Patch a name in the module that defines it.

| path | purpose |
| --- | --- |
| `src/koi/engine.py` | hub: `Engine`, tick loop, state, shutdown |
| `effort.py`, `effortstats.py` | thinking effort per role and ticket size: levels, defaults, choice; how each level did |
| `role_defaults.py` | `RoleConfig`, `ROLES`, default roles and the built-in model routing |
| `config_models.py`, `config_build.py`, `settings_models.py` | the `models:` section: tiers, model names per agent tool, validation; building one config dataclass; the generated `models.*` settings |
| `escalation.py` | why a run got a stronger model: the wording of the failures, the run a retry starts from, opus runs by cause; no AI |
| `fix_rounds.py` | fix rounds with only small review findings: the kinds that count as small, when the next build run may use the medium tier, the wording of the reason; no AI |
| `quality_bias.py`, `quality_cost.py` | `models.quality_bias`: which roles, sizes and risks run on the strongest tier (pure); its expected cost per week for `koi get models` |
| `same_files.py` | which tickets hold which files (`touches`), who must wait for a file and the sentence that says so (`limits.max_same_file`); no AI, no store |
| `agent_output.py` | checks of files an agent wrote (ticket files of a split) before koi acts on them; no engine import |
| `ticket_ids.py` | how a ticket id is written and sorted: plain numbers for new tickets, padded ids of older boards; `Board.resolve` finds the real id from any spelling |
| `broken_tickets.py` | ticket files koi cannot use: `BrokenTicket` (file, line, error, its fix), `BrokenTicketError`, the header/id/file name check; `Board` calls it when it reads a file |
| `archscan.py`, `archtwins.py` | starting points for an architecture review, no AI: changed and growing files at a git revision and the capped markdown report; pairs of functions that look built twice (Python by syntax tree, JS/TS by name; pure). Hints only, nothing calls it yet |
| `arch_review.py`, `engine_parts/architecture.py` | the weekly architecture review: when it is due or skipped, its stage, the one cleanup ticket (pure); `ArchitectureMixin` files the ticket, gives the run the scan and acts on the result |
| `settings_schema.py`, `settings_sections.py`, `settings_registry.py`, `settings_values.py`, `settings_text.py`, `settings_page.py` | behind `settings.py`: what a `Setting` is; the tables of settings (add one here); the registry and lookup; parsing, validation and scopes of values; values and the docs table as text |
| `config_sections.py`, `config_builders.py`, `config_secrets.py`, `config_template.py` | behind `config.py`: the sections of a project yaml as dataclasses with defaults; building and checking the sections that need more; secret names, `.env` files and precedence (patch `_from_files` here); the yaml a new project starts from |
| `supervisor_parts/` | mixins of `Supervisor` (they never import `koi.supervisor`): `scheduling.py` (which agents start across projects, the shared usage gate), `state_file.py` (`state.json`, paths and request files of `koi up`), `restart.py` (smoke test of koi's new code, then restart) |
| `ops_status.py`, `ops_brain.py`, `ops_cost.py` | behind `ops.py`, which keeps the actions: texts about tickets; the brain steps when a ticket ends; the cost and usage texts |
| `gitcore.py`, `gitworkspace.py`, `gitremote.py`, `gitmerge.py` | behind `gitops.py`, which keeps the history questions and `delete_branch`: run git, refs and trees; the scratch repo of a run; fetch, push and pull requests; merges |
| `runner_doctor.py`, `project_doctor.py`, `skills_doctor.py` | `koi doctor` checks behind `doctor.py`: where runs happen (runner, image, parity, CI); a project's own data; the skills of each role and those no run opens |
| `skills_add.py`, `skill_github.py`, `skill_users.py`, `skill_runs.py`, `store_skills.py` | behind `skills_cli.py`: `koi create skill`; a skill folder on GitHub, fetched with git and never run; who gets each skill, by the engine's own `role_for` and `run_stage`; what a run got and opened, and its table |
| `brain_usage.py`, `brain_runs.py`, `store_brain.py` | what a finished run read from the brain and from code (pure parser and report); recording it; its table |
| `stream_calls.py` | the tool calls of a claude stream paired with their results (read through `streamfile`) and the text of a result; shared by `brain_usage.py` and `mcp_usage.py` |
| `brain_index.py` | behind `brain.py`: the generated index of the area notes that agents read first (pure) |
| `brain_rules.py`, `brain_log.py`, `brainparse.py` | behind `brain.py` and `brainsplit.py`: what a valid note is and how it is read; writing the append-only notes and the atomic write of notes; reading an oversize note for a split |
| `ui_work.py` | which tickets are design work (`is_design`, for `when: design` gates) or change a user interface, and the design guide `run_start.py` puts in their prompt (pure) |
| `fixed_values.py` | values koi decides itself that were settings once, with the reason; read as `fixed_values.NAME` when used |
| `removed_settings.py`, `removed_models.py` | the table of settings koi no longer has; `clean` takes them out of the yaml of one file (pure; every load calls it), `clean_files` edits the files once when a command starts. Temporary |
| `removed_identity.py` | what the removed `git.commit_identity` means for `git.co_author`, read from koi.yaml and the project file together (pure). Temporary |
| `removed_mounts.py`, `removed_checked.py` | what the removed `runner.mounts_rw` means for `rw` entries (`ro` unless it was true; pure) / the projects whose file was cleaned or written by this koi (`config/projects/.checked`): only there `rw` counts. Temporary; that `rw` from `defaults:` is `ro` is permanent and in `mounts.machine_wide` |
| `removed_fallback.py` | what koi says when a `fallback_tool` now counts for more stages than the removed `fallback_stages` named (pure). Temporary |
| `yamlflow.py`, `envedit.py`, `filewrite.py` | behind `yamledit.py`: deletes from mappings on one line (pure text); edits of `.env` text (no file access); atomic writes and config backups |
| `release_decide.py` | behind `release.py`: the pure rules of when to release, and the small model's question and answer |
| `engine_parts/common.py` | constants and pure helpers shared by Engine and the mixins |
| `engine_parts/live_config.py`, `project_off.py` | `LiveConfigMixin`: re-reads a changed project file, hands the values to the runner and (through the Supervisor) the budget, prepares a new work branch, and the few steps of a project with `project.enabled: false`, which `project_off` leaves out once nothing of it is going |
| `container_limits.py` | the CPU and memory limit as agents and test containers are told it: the exports for their scripts and the prompt line |
| `engine_parts/schedule.py` | `ScheduleMixin`: candidates, `try_start`, fallbacks, `schedule`, `prepare_schedule`, `ready` |
| `engine_parts/models.py` | `ModelsMixin`: `choose_model`, floors, tiers, exploration, `_tool`; `FirstRun` = the same choice for a first run, for the role card |
| `engine_parts/gate.py` | `GateMixin`: runner gate, infra failures, pauses (`is_paused`, `usage_paused`) |
| `engine_parts/run_start.py`, `runs.py`, `outcomes.py`, `verdicts.py` | run lifecycle, stage outcomes, verdicts |
| `run_recovery.py` | goes on with a run on which koi was killed while it started it (a running row without a `handle`) or processed its result (the note `run_finishing:<run id>` in the state store: what the ticket looked like, which steps are done). A new step of finishing a run that must not happen twice goes through `Engine._once`, also when it only writes a log line, an event or a decision before the ticket moves on (`tests/test_run_recovery_steps.py` compares each outcome with and without a kill). `end_interrupted` is the one ending of a run that was cut off or stopped by a person (row, ticket log, event, notice); `finished_event` is the one `run_finished` event of a run that came to its own end |
| `engine_parts/drops.py` | `DropsMixin`: turns the branch of a dropped ticket into the tag `dropped/T-x`; the rules are in `dropped.py`, drop (`koi delete`), putting back (`status=backlog`) and `without=` in `drop_ops.py` |
| `engine_parts/person_stops.py` | `PersonStopsMixin`: stops the work on a ticket a person closed, paused or moved away; the rules are in `person_stop.py` (field `human_status`) |
| `run_control.py` | `restart`: ends one running agent for a person so that its stage starts again; the supervisor calls it for the dashboard's `restart_run` request |
| `engine_parts/builder.py` | `BuilderMixin`: what happens after a builder run; `_split_from` splits or closes a ticket, `_plan_meta` reads what the run rated |
| `runners/containers.py` | container names (`RUN_PREFIX`), labels (`RUN_LABEL`, ownership), removal of leftover containers, and CPU and memory of running ones (`stats`) (no engine import) |
| `agent_images.py` | agent image state, stale rebuilds and tags in use; `replacing`, the one way a new image takes over a tag |
| `toolchains.py` | language versions a project needs and the agent image lacks (`toolchain_files.py`, `toolchain_spec.py`, `toolchain_image.py`) |
| `project_image.py`, `toolchain_recipes.py`, `image_need.py` | the agent image of one project: whose image it is, build, rebuild on the shared one, prompt line; the table of versions koi can add and the Dockerfile steps (pure; those of declared tools are in `project_tools.py`); the daily look and its IMAGE row in Needs you |
| `project_tools.py`, `tool_files.py`, `tool_secrets.py` | the tools a project declares: parse, hash, Dockerfile steps (pure); the person's own files as hashed copies in the build context; secrets for the install steps only, hidden in Docker's output |
| `tool_approval.py` | project tools that wait for a yes: the PROJECT-TOOLS rows, the recorded yes, the job that builds once for it, and which tools agents have (`built`, `standing`) |
| `tool_requests.py`, `engine_parts/tool_waits.py` | tools agents ask for (`tool_requests` in result.json): check, store, refuse; `ToolWaitsMixin` holds a ticket that cannot go on without one and sends it back |
| `engine_parts/merge.py`, `merge_complete.py` | merge queue and merge completion |
| `engine_parts/baseline.py`, `old_failures.py`, `failed_tests.py` | `BaselineMixin`: in small-changes projects tests the target branch once when a merge, hotfix or release fails, keeps the result (a sweep saves it too), and tells the agents; the record, the comparison (new, old, cannot tell) and all its sentences (pure); the names of failing tests in the output of the common test tools, also used by `sweep.py` (pure) |
| `engine_parts/merge_lane.py` | one merge at a time: the ready tickets that wait for the slot are tried again when it is free |
| `engine_parts/activity.py`, `activities.py` | `ActivityMixin`: the one list of what runs now, with and without AI; its kinds, words and counts (pure) |
| `engine_parts/queue_state.py` | merge and release holds, the queue snapshot |
| `limit_reasons.py` | the wording of every limit a ticket waits for, and `summary`: the one status, queue and dashboard name (pure) |
| `glance.py` | the short words, window states (ok, slow, stop) and bars of [glance.md](glance.md), one source for terminal and dashboard (pure) |
| `quiet_events.py` | a repeated event is written again only when its key changed or an hour passed (last key in the state store, `quiet:<kind>`) |
| `idea_skips.py` | the ideas koi did not file: one event per pass, the count in the digest |
| `feed.py`, `feed_words.py`, `feed_shell.py` | a run's `stream.jsonl` as readable lines (words, thoughts, steps) with its phase, for `koi logs` and the live view; one tool call as a sentence; what a shell command is about (pure). `transcript.py` is the raw view |
| `run_signals.py` | what a run did so far, from the feed: changed files with a diff preview, test results over time, turns and context, and their texts (pure) |
| `run_load.py` | CPU and memory of the running agent containers, read from Docker on a thread and given to the dashboard through state.json (`run_load`) |
| `refusals.py` | how a call the agent's tool refused is told from one that failed, and the sentence people read about it (pure) |
| `role_shell.py` | shell rules and prompt line of the roles without the whole shell (pure); `scripts/shell_rules_check.py` checks them against the installed `claude` CLI |
| `run_warnings.py`, `engine_parts/run_watch.py` | signs that a running agent loops or hangs: rules and texts (pure) / the watcher of the loop: looks every 30 s, keeps its state in `run_warnings` of the store, tells the owner once per run and sign |
| `run_folders.py`, `streamfile.py`, `disksize.py` | how long run folders stay (`runs.keep_days`, the job `run_cleanup`, the doctor line); a transcript on disk, plain or compressed, for every reader; the size of a folder (no engine import) |
| `home_cleanup.py`, `home_backup.py`, `upkeep_lock.py` | the daily jobs `home_cleanup` (stopped containers, old images, branches of finished tickets, databases, koi.log) and `backup` (archives of settings, boards and brains); the lock that lets one project at a time do machine-wide work (no engine import) |
| `finished_branches.py`, `gitclean.py` | which branches finished tickets left, what koi pushed, the cleanup and the list in `koi doctor`; the git steps for it and for the branch of a dropped ticket (no engine import) |
| `run_redact.py` | hides secrets in text of a run that koi copies to the board or the next agent: known values, and what looks like an env dump |
| `pacing.py` | the even pace of the session and the week up to the stop line (`Pace`, `pace_of`), its limits, the forecast, where a paused window goes on again (`fixed_values.PACE_RESUME_MARGIN`) and `PaceHold`, the windows koi waits for |
| `shared_budget.py` | which projects wait on the shared Claude budget (only those that can run claude), and which budget `billing.mode` asks for; checked after a reload and every round |
| `tool_hold.py` | the hold on one tool after its own usage limit |
| `outage.py` | an outage of a tool's AI service: which run ended on one, and the growing wait of that tool; `engine_parts/gate.py` acts on it |
| `yours_first.py` | while usage is ahead of its pace: which tickets koi filed itself wait for the person's |
| `unstarted.py` | after each scheduling round: why a candidate did not start |
| `queue_places.py` | where the saved queue snapshot puts each ticket (running, next, waiting, merge line): the one reading behind `koi status`, `koi get tickets` and `koi get tickets -o json` (pure) |
| `merge_queue.py` | order of waiting checks and ready merges, and the `merge_queue` list of the queue snapshot (pure) |
| `proof.py`, `proof_pick.py` | the proof files of a ticket and the words for what was left out (`left_out`); which files are kept when a run left more than 12 |
| `engine_parts/proof_gate.py` | `ProofGate`: collects the proof of coding runs and holds back review without proof or a `no_proof` reason |
| `engine_parts/damage_gate.py` | `DamageGate`: measures each coding run's diff and sends unrelated deletions, and in small-changes projects files with a rewritten format, back before review |
| `file_format.py`, `textfile.py` | whether a diff changed the line endings, byte order mark or encoding of a whole file (git only), and the note about it; reading and changing a repository's text file so that every other byte stays |
| `build_compare.py` | medium builds started on the medium against the strongest tier by the cost of the whole ticket, and the result sentence of `koi get models` (reads only, changes no setting) |
| `damage.py`, `damage_report.py`, `store_damage.py` | the damage of one diff (git only); reverts, later bugs and totals per ticket and model, `harm` for the model choice; the `damage` table |
| `pr_text.py` | what koi says about a finished ticket to the person who merges it: title and text of the pull request (with the repository's template), the merge command, the question about a branch deleted on the remote; no AI |
| `ok_scope.py` | which changes after an OK keep it (tests, docs) and the sentences about it; the files come from `gitmerge.changed_since` (pure) |
| `engine_parts/approvals.py`, `gates.py` | `ApprovalMixin`: asks for an OK in approve stages, passes the ticket on or sends the answer back; the question and the decision in the ticket's `gate` (no engine import) |
| `engine_parts/resolver.py`, `shipping.py`, `hotfix.py` | conflict resolver, ship groups and publish, hotfix lane |
| `engine_parts/deploying.py`, `deploys.py`, `deploy_process.py` | `DeployMixin.deploy_tick`: starts, follows and reports deploys; state, requests and targets (what is due); the detached command on the host, its files, its end and `look`, the one answer to what it does now |
| `remote_data_jobs.py`, `remote_data_doctor.py` | the fetches of `data.remote` as jobs and Needs you rows (reads state, queues requests); their `koi doctor` warnings |
| `engine_parts/remote_fetch.py`, `remote_data.py`, `remote_data_config.py` | `RemoteFetchMixin.remote_data_tick`: starts and follows the fetches of `data.remote` (with `deploy_process.py`); state, requests, what is due and the swap of the copies; the setting |
| `engine_parts/integrate.py`, `releasing.py`, `release_auto.py` | integrate early, release, automatic release |
| `release_recover.py` | the record of a release while it is published and what git says became of it; `ReleaseMixin.settle_release` acts on a leftover one (no engine import) |
| `first_tool.py`, `tool_offer.py` | which AI tool a new project gets; the same choice through state.json and the request file for the dashboard |
| `ci_results.py`, `ci_host.py`, `engine_parts/ci_watch.py`, `ci_results_doctor.py` | failing tests on the git host: watched commits, series, item and bug (pure); the requests to GitHub; `CiWatchMixin.ci_watch_tick` reads on its own worker thread; the lines of `koi doctor` |
| `tool_update.py`, `tool_smoke.py`, `tool_versions.py` | the weekly job that updates the agent CLIs in the image: build, swap and last result; the check of the new image; packages, pins and the npm registry |
| `image_refresh.py` | the job of a usage pause: agent image on an updated base, next tool update built ahead |
| `package_cache.py` | the pip and npm downloads the runs of a project share: folder, variables for the runners, size limit |
| `verify_env.py` | the fixed variables of the project's test command for agent runs: read, filter, prompt sentence |
| `engine_parts/housekeeping.py`, `idle.py` | digests, brain upkeep; idle work |
| `kai/` | the kAI assistant: its home `~/.koi/kai` (`home.py`, `permissions.py`), setup mode for `koi init` (`setup.py`, `setup_prompt.md`; the command's flow is `commands/init_cmd.py`), the `koi-kai` container (`container.py`), what it can see (`mounts.py`; `birth.py` = when a file was created, to notice a replaced one), the check from inside (`guard.py`) its start script (`session.sh`, `tmux.conf`), and the `koi` command inside it: what works there (`inside.py`) and its `koi doctor` (`doctor.py`) and the terminal server on a unix socket (`term.py`, WebSocket frames in `ws.py`), and starting it for the dashboard (`requests.py`; the endpoint is `web/api_kai.py`), see [kAI](kai.md) |
| `web/` | the dashboard: `server.py` (host check, pairing gate, routing), one `api_*.py` per area (`api_board`, `api_closed`, `api_home`, `api_activity`, `api_proof`, `api_gates`, `api_data`, `api_actions`, `api_kai`), `phone_login.py` (pairing, sign-in again and the cookie of the LAN port), `common.py`, `assets.py` and `static/`. It has only the endpoints the page uses; settings, workflow, MCP, models, jobs and releases are `koi` commands, see [dashboard](dashboard.md) |
| `split_groups.py` | split ideas as groups: parts, progress text, order; the board's Split column, the ticket view, the SPLIT rows of `koi status` and the card of `koi get T-3` |
| `house_rules.py` | the project's house rules: read, add, edit, remove, the copy for one run (`ctx/house-rules.md`), the names a review may report (the commands are in `commands/rule_cmd.py`) |
| `rule_proposals.py` | house rules agents propose (`house_rules_proposed` in result.json): check, store (one state key each), accept, dismiss; `commands/rules_todo.py` is their part of `koi get todo` |
| `knowledge.py`, `knowledge_doctor.py` | notes from outside the repo that agents read first (`knowledge.sources`): parse, choose and copy for one run; `koi doctor` warnings |
| `brainmaint.py`, `brainpaths.py`, `brainprune.py`, `brainlinks.py`, `mdcode.py` | brain checks and fixes without AI; what became of a file in git (moved, split, deleted); paths in tables and plain lists (pure); links to notes koi deleted or that were lost; markdown without its code (pure) |
| `mcp_cli.py`, `mcp_edit.py`, `mcp_import_cli.py` | `koi create\|set\|delete mcp` and the shared helpers; `koi edit mcp` (hides secrets in the editor and puts them back); `koi create mcp --import` |
| `commands/project_create.py`, `commands/device_cmd.py` | `koi create project` (a new idea, or `--repo`); paired phones: list, pairing code (also for `koi dash --lan`), sign out |
| `commands/stage_set.py` | `koi set workflow --stage ID tool=NAME mcp=A,B`: one stage, with the person's yes for servers that write outside the repository |
| `things/`, `commands/cli_help.py` | the table of things and verbs: the parser and its help (`parse.py`), the table of [cli.md](cli.md) and the lists in kAI's brief (`markdown.py`); `koi -h` on one screen |
| `commands/pairs.py`, `commands/editor.py` | what `koi set` and `koi edit` share: KEY=VALUE words; a private copy in the editor, saved only when valid |

## Times in sentences

`src/koi/times.py` owns the weekday-and-time format of times inside sentences and the token rule (date formats such as `textfmt.when` are not covered). Stored or dashboard text carries its UTC token; text shown by the CLI goes through `times.localize`. `pause_text`, `gate_text`, `speed_info`, `Usage.summary` and `ops_status.decision_text` take `raw=True` to keep the token. `src/koi/speed.py` holds the gate and speed sentences.

## Dashboard API

For developers; the routes are in `src/koi/web/server.py`. The page is the only client: everything else is a `koi` command,
and a removed endpoint answers 404. Every POST needs the page's token.

- **Times:** sentences in the API, `state.json` and `--json` output carry UTC tokens (`2026-12-22T20:23+00:00`); other times are ISO. The page formats them in the browser's language and timezone. `koi dash` and `koi up` pass the host's timezone (`TZ`) to the container for text the server formats itself.
- **Without the repository:** in Docker only `~/.koi` is mounted. Shared-file hints then use plain string overlap, sizes of data come from koi, and what cannot be read is a line in `warnings` of `GET /api/projects/{p}/tickets/{id}`. Actions on the host (projects, fetches, kAI) are request files the running koi handles.
- **Overview:** `GET /api/overview` has `speed` (`cause`, `text`, `detail`, `short`, `word`, `paused`, `windows`, `settings`; a `state.json` of an older koi without some of them still renders), `disk` (size of `~/.koi`, measured at most every 10 minutes, symlinks not followed), `requests` (results of request files) and `ai_tools` (`detected`, null when unknown; `choices`; `default`; `local`), which the running koi refreshes every 5 minutes.
- **Projects:** `POST /api/projects` takes `name`, `idea`, `priority` 1-5 (else 400; default 3), `tool`, `local_model`, `local_url` and `setup: true` (needs `idea`; opens kAI's setup chat). It returns `request`, the name of its later result in `requests`. A wrong value is a 400 and nothing is created; without `tool` koi takes the default of its machine.
- **Needs you:** `GET /api/gates` (`gates`, `holds`, `deploys`) and `GET /api/actions` (steps, data, rules). `POST /api/actions/<ticket>/<id>/resolve` or `/apply` takes `{"project"}`; `POST /api/data/<name>/allow` (`{"id", "paths"?}`), `/skip`, `/fetch`, `/dismiss`.
- **Tickets:** `GET /api/projects/{p}` (board: `tickets` are the open ones, `closed` has `total`, `auto` and `rev` of the done and dropped ones; `deps` from `koi/depgraph.py`, `done_today`), `GET /api/projects/{p}/closed?offset=0&limit=20&auto=1` (done and dropped tickets, last closed first by `closed_at` in the ticket header; at most 100 a page; `auto=0` leaves out koi's own; load again when `rev` changed), `GET /api/queue`, `POST /api/projects/{p}/tickets/{id}/priority` and `/kind`.
- **Files:** `GET /api/projects/{p}/runs/{id}/shots` and `/api/projects/{p}/tickets/{id}/proof` list names, `.../{file}` serves one: plain names of allowed types inside that folder, never symlinks. A pull request is a link only when its address is `http://` or `https://`.
- **Assets:** `/koi.css` and `/app.js` are bundles of `static/css/` and `static/js/`. The kAI terminal (xterm.js) and its fonts come from `/vendor/`, loaded when the panel first opens; nothing comes from another host. Motion is pure CSS and off under reduced motion; every colour pair meets WCAG AA.
