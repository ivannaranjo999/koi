# How koi works on its own

Planning, scheduling, models, pacing, queue reasons and idle jobs. Merging and releases are in [merging.md](merging.md).

- **Product decisions:** the builder is the product owner. Agents' questions and stuck tickets go back to it. You're asked only when a wrong guess is costly or permanent (see [When an agent asks you](#when-an-agent-asks-you)).
- **When a ticket enters Building:** as soon as a run of a role that writes code (builder, uiux) starts on it. A `planned` ticket moves to the next stage at that moment, and a `backlog` ticket moves to `in_progress` if its Ideas stage runs such a role and the workflow has an `in_progress` stage for one (the `default` and `design` presets, or a custom workflow; without that stage it stays in Ideas). A role that writes no code, such as [a planner of your own](#your-own-stages-and-roles), leaves its ticket in Ideas. A ticket that started from Ideas carries `started_from: backlog` in its front matter: the Ideas stage's settings and `on_pass` still apply, and the builder may still split it. A failed, interrupted or restarted run leaves it in Building and koi runs the same role again; if it needs you, `koi retry` sends it back to Ideas (with work on its branch it still [shows in Building](tickets.md#a-ticket-that-comes-back-with-work)). koi removes the field when the ticket changes status. A pause ends it too; when you resume while that run still works, the ticket goes back to Building with the field, else to Ideas until the next run starts (shown in Building when its branch has commits).
- **All projects together:** `max_agents_total` in `config/koi.yaml` (optional) caps all agents across projects.

- **Not a bug:** a builder that investigated a bug report from Ideas and found no bug can close it straight to `done` with `resolution: not_a_bug` (log line, decision and notification; the findings stay in the ticket's `## Investigation`). See [roles.md](roles.md).
- **No collateral damage** (40 lines): a diff that deletes or rewrites code outside the files the plan named goes back to the coding role before review, unless its `result.json` gives a `removal_reason` ([details](roles.md#damage-what-a-change-broke-besides-its-job)).
- **Old code stays as it is:** koi's diffs, test output, merges, conflict rules and releases work with files that are not UTF-8 (Latin-1, Windows-1252) and with CRLF line endings, and koi writes every byte it did not change back as it was. In an existing project (`code.small_changes: true`) two more things hold:
  - *A file that was rewritten as a whole goes back* to the coding role before review: CRLF turned into LF (or the other way round), Latin-1 turned into UTF-8, special characters lost, a byte order mark added or removed. The agent reads which file, what changed and how to restore it. A `removal_reason` does not cover it, and it counts as a failed attempt. Files that `.gitattributes` leaves to git (`text`, `eol`) are not checked for line endings; lock files, generated and vendored files are not checked at all. If a ticket really is meant to convert files, set `koi set config code.small_changes false` until it is merged.
  - *Long old files are fine:* the size note for the reviewer names only files the ticket adds, not an old file of 5000 lines that grew.
- **Proof before review** (`proof.mode`, default `require`): a coding ticket goes to review only with proof from its coding runs or a reason why none is possible. Proof is what the builder or uiux leaves in `out/proof/` (text or images) or `out/shots/` (images) of a successful run with commits; with several coding roles, any one of them counts for the round. The reason is `no_proof` (at least 10 characters) in `result.json` or in the ticket's front matter (a split sets it on docs or CI parts). Files are kept in `~/.koi/state/projects/<n>/proofs/<ticket>/` and listed in `proof.json`, the ticket's `proof` field holds their count, the reviewer sees the latest run's files in `ctx/proof/` (at most 12: [which ones](roles.md)), and `koi describe T-x` shows the `proof` decision (`attached`, `none` with the reason, or `missing`). Modes: `require` (with neither, the run counts as a failed attempt, the agent gets a handoff saying what to do, and after the usual retries the ticket is re-planned), `warn` (it goes on to review with a "no proof attached" note), `off` (nothing is collected or checked). Set `proof.run_command` and `proof.url` to tell agents how to run the product (see [settings.md](settings.md)).
- **Split priority:** tickets the builder splits off inherit the parent's priority. A child file can set its own `priority` only with a `priority_reason` (one sentence); koi then keeps that priority and logs the reason on the ticket. Without a reason the file's `priority` is ignored (T-118).

- **Scheduling order:** when several tickets can start, koi picks bug fixes first, then priority (1 first), then tickets further along the workflow as a tie-breaker (in_progress before planned, review before in_progress, and so on, so work closest to done finishes first), then the non-overlapping `touches` preference and ticket number (T-232 put priority before stage; before, a closer-to-done ticket beat a higher priority). Stage order is the workflow order (`workflow:`); backlog and planned tickets count as the same stage, so ideas and plans are ordered by priority only. The order only decides who starts first; `billing.max_parallel`, budgets and the `touches` cap are unchanged. While usage is ahead of its pace, tickets koi filed itself go after yours ([below](#your-tickets-first-while-usage-is-tight)).
- **Overlapping tickets:** the builder lists `touches` (files or globs) on a ticket, and koi runs tickets in parallel only while they touch different files. `limits.max_same_file` is how many in-flight tickets may touch the same file: 1 in new projects (one agent per file), 3 in projects created before that. To switch an older project: `koi set config limits.max_same_file 1`.
  - A ticket holds its files from the start of building until it has merged, Merging included. One that waits for a person (Needs you, paused, an OK) does not hold them. With `git.auto_merge: false` the next ticket on that file waits until you merge the branch; `koi get tickets` names the ticket to merge.
  - A ticket that must wait shows the ticket that has its files (or `same files`) in `koi get tickets`; `koi get tickets --queue` and the `note` of `koi get tickets -o json` name the file: `waits: src/a.py (T-003 has it first)`. A ticket that already has a branch never waits for a file.
  - Tickets linked with `ships_with` never wait for each other, because they merge together.
  - Union-merge files such as `CHANGELOG.md` never count. Tickets without `touches` are not restricted: koi cannot know their files.
  - Among tickets of equal priority, the ones that don't overlap in-flight work start first. `koi describe` and the dashboard drawer say "shares <file> with T-xxx (will merge)". If a branch stops merging cleanly onto the base, it goes back to the builder (or uiux) to rebase (needs git 2.38+).
- **Models:** the builder rates each coding ticket small or medium, never large: a bigger job is split into pieces of about 15 agent turns (one module plus its tests), and koi stores any large coding ticket as medium. Small work runs on Haiku, normal work on Sonnet, large tickets and the code of sensitive medium ones on Opus (other agent tools have their own names per tier, see [models per agent tool](executors.md#models-per-agent-tool)). `models.quality_bias` weighs success against cost where code is written and reviewed (builder, reviewer): `balanced` (default) runs their large tickets and the builds of sensitive medium tickets on the large tier (see [the table](#the-model-a-build-starts-on)), `quality` all their medium and large tickets, `cost` keeps the cheapest good-enough model (Sonnet for both, or cheaper once learned). On the work it lifts, learning never picks a lower tier, with one exception: with `quality`, a small share of first medium builds [tries Sonnet](#trying-the-medium-model-on-lifted-builds). Which tier each role and size gets is built in; `models.quality_bias` is the knob, and `roles.<role>.model` pins a role to one model. Small tickets and all other roles stay cheap (uiux runs large tickets on Sonnet). `koi get models` shows the expected cost per week. For another agent tool, name its large model too (`models.tools.<tool>.large`), or lifted work runs on that tool's own default. A run moves up one tier after 2 failures at the same tier, and always on the last allowed attempt. The turn cap fits the ticket: the role's built-in turns (below) are the floor; with 5 or more finished runs of the same role and complexity in 60 days (and the same agent tool) the cap is 1.25 x their p90 turns (runs that ran out of turns count with the turns they used), without history it is the floor times 1.0 (small), 1.25 (medium) or 1.5 (large), plus 50% for uiux; never above 3x the floor; a stage `max_turns` is used verbatim, and the run event shows the cap and why. Built-in turns per run, not a setting: builder 60, uiux 30, reviewer 25, resolver 30, architect 60, a role of your own 60. The coordinator also learns from its own run history: after each ticket merges (or bounces, fails, is re-planned) its runs are judged good or bad, and per role, complexity and risk koi picks the cheapest model whose success rate, after damage, is within 10 points of the best, once each has 5 judged runs (older runs count half as much every 30 days). Damage lowers what a run judged good counts for: to 0 when its ticket was reverted or got a bug after the merge, by half when it deleted tests without a reason, and by half when it removed unrelated code without a reason (only possible with the check off). See [Damage](roles.md#damage-what-a-change-broke-besides-its-job). Sensitive tickets and work lifted by `models.quality_bias` never go below the default tier (except the tried builds below), escalation and the kept floor still raise it, and fixed models win. When the reviewer asks for changes it sets `blocking_kind` in `result.json` to `code` or `docs` (missing or invalid counts as `code`). A `docs` bounce (only docs, changelog, comments or style) still counts in `bounces` and its limit, but is also stored as `docs_bounces` and never lifts the next builder or uiux run above Sonnet (or above the tier it is routed to); only code bounces and failed attempts escalate as above. **Small fix rounds** (T-580): the reviewer also names the kind of each finding (`finding_kinds`: `docs`, `changelog`, `house_rule`, `missing_test` or `code`). When none is `code`, the next builder or uiux run uses the medium tier instead of the large one, once: `small fix: sonnet instead of opus, the review found only docs and changelog (run 12)`. If that run is rejected, fails or runs out of turns, the normal model takes over, also when the next findings are small again (a re-plan allows one more cheap round). Unknown or missing kinds, failed tests on the merged code, sensitive tickets, a kept floor, fixed models and tickets whose build already tried a cheaper model (`explore: …`) never get it, an outage keeps it, and these runs do not count in the learned stats. In a reviewer prompt of your own without `finding_kinds`, `blocking_kind: docs` counts as docs. Escalation is local: it applies to the stage and role that failed, for its retries only (the next stage starts from its own routing or learned pick). After an escalated success the kept floor steps one tier down; a re-plan resets to normal routing unless the failure was about model quality (then only the failing role keeps a floor, `min_tiers`). Escalated runs are flagged (`runs.escalated`) and never count as evidence in the learned stats, nor do out-of-turns runs. Every run records why its model was chosen (`runs.model_reason`, shown in the ticket's Details, `koi describe T-x`): `escalated: sonnet → opus after 2 rejections (last: reviewer haiku, run 727)`, `... after 1 failed attempt (no_result, run 616)`, `default routing: ...`, `learned: ...` or `kept on sonnet as in run 726 after 1 rejection (...)`. A retry of a stage starts from the model its first run got, also when that was a learned or explored cheaper one: one rejection never moves it up, and a rebase after a merge conflict or a continued run keeps the model. A re-plan, a new size or risk, or work lifted by `models.quality_bias` picks anew. `koi get cost`, `koi get cost --overhead` and `koi get models` count the opus runs by cause (`escalation`, `default`, `learned`, `fixed`, `other`); `koi get cost --overhead` also shows the opus share of cost and the cost of escalated runs. Runs from before T-205 keep the reason they were stored with. All of this is configurable under `models:` in `~/.koi/config/projects/<project>.yaml`. A stage always escalates at least once before it uses up its attempts (the last allowed attempt runs one tier up, unless already on the top tier), and a run that runs out of turns without progress moves the next run of that role one tier up (T-358).
- **Thinking effort** (T-393): each run of Claude gets a level (`--effort`); `default` passes nothing, the same as an interactive session. Other tools (codex, commands) ignore it. The levels are built in and koi saves tokens first: small tickets (builder, uiux, reviewer) use `low`; large ideas and bug tickets use `high` for the builder (for a bug ticket this replaces the level of the size); everything else, also the resolver and the architect, stays `default`. Sensitive tickets and escalated runs never go below `default`. Each run records its level (`runs.effort`), and `koi get models -a` compares success, sent-back runs, cost and tokens per level over 90 days.
- **Run pacing:** each run's prompt states its turn budget (the run's cap: the role's built-in turns, unless learned or set by the stage) and tells the agent to stop new work at 80% of it, commit, and write `handoff.md` (Done / Not done / next step) and `result.json`. Agents also read files by line range or grep and keep test output short. The prompt also says to finish before the last 2 turns and to leave `handoff.md` as a short progress note if not done. When any run (every role, with or without commits) ends with `error_max_turns`, koi does not count a failed attempt or raise the model tier: a new run of the same role and model continues from the handoffs (`continuations` +1, at most 3 per stage; if the run left no handoff koi adds a coordinator handoff with the end of its transcript; koi's own secrets, those of MCP servers, values of names such as `..._TOKEN=` or `..._PASSWORD=` and passwords in URLs are replaced by `***`). A continuation shows as outcome `max_turns_continue`, a log line `out of turns -> continued (k/3)` and a `continue` decision in `koi describe T-x`. A run that ends out of turns without progress (it added no commits to the branch and wrote no new handoff text) does not fail on a tier below the top, even on the first out-of-turns run: the next run of that role moves one tier up and continues (T-358). On the top tier or with a fixed model, the first such run continues on the same model and a second one in a row fails the run as usual (`out of turns N times without progress`). A fourth out-of-turns run of a stage always fails (`out of turns 4 times (limit 3 continuations)`). A failed run then follows the normal path: attempt +1, the tier can escalate, then re-plan or needs_human. A stage that passes resets the counters. Infrastructure failures (the run could not start, Docker or the machine failed, a run lost to restarts 3 times) are never model failures (T-335): no attempt, no escalation, no kept floor, no re-plan; after 3 in a row the ticket goes to `needs_human` (`koi describe T-x` shows `not counted as a failure`). On start koi drops floors whose role only ever failed that way and never finished a run (`floor_dropped`); `koi retry` resets the infra counter. When failures raise the tier, the model reason reads `escalated to <model>: N failures of <lower> on this stage` (or says the floor was kept after a re-plan).
- **Queue reasons** (T-329): every rule that orders, holds, skips or limits a start records why, and each tick koi saves a snapshot of the queue (rank and reasons per ticket, plain code, no AI) in the project's state store under key `queue`. The contract and the known reason codes are in [docs/queue.md](queue.md).
- **MCP health gate** (T-369): servers listed in a stage's `mcp:` are health-checked before a run starts (background probe, result reused for 5 minutes). A down server holds the ticket (no attempt counted). Used servers are re-checked every 30 minutes; you get one notice when one goes down and one when it works again. See [MCP health checks](mcp.md#health-checks).
- **Docs:** every change must update the README, `docs/`, help text and `CHANGELOG.md`. The reviewer rejects changes without them.
- **Reboots and crashes:** if the machine shuts down mid-run, run `koi up` again. Runs that were cut off (no exit code, no result) are marked interrupted, their work is kept, and the stage restarts without using an attempt or moving up a model. The same command goes on after koi itself was killed (`kill -9`, out of memory, power loss) in the middle of a step:
  - *While it started a run:* the run is marked interrupted and the stage starts again. No attempt is counted, and a cut start of the conflict resolver is not one of its tries or of the ticket's 3 resolver runs. If the agent's container was already running, koi finds it by its labels and removes it first, so two agents never work on one ticket; what that agent did is not used. While Docker does not answer, koi cannot know, so the ticket waits and koi tells you once.
  - *While it processed a finished run:* koi goes on with the result it already has. The stage does not run again, and the handoff, follow-ups, human actions and cost appear once. Only the one step koi was killed in can leave a second log line or miss its message. If you moved, paused or dropped the ticket meanwhile, it stays where you put it.
  - *With `runner.kind: local`* there are no labels. If koi is killed in the instant between starting the agent and saving its process id, it cannot find that agent. It removes the agent's checkout and starts the stage again, but the old process may go on until it ends: look for `run.sh` in `ps` and stop it yourself. Its result is never used.
- **AI service outage** (T-516): a run that ends because the AI service is overloaded or cannot be reached (HTTP status 500 or more, or an error such as `overloaded`, `service unavailable`, `connection error`) is not a failure of the ticket. It ends as `interrupted` with outcome `outage`, its work is kept, and the ticket stays in its stage: no attempt, no re-plan, the same model next time. A conflict resolver run loses no try either. koi then starts no run of that tool for 1, 2, 4, 8 and at most 15 minutes, longer after each outage in a row, and starts over once a run gets through. Other tools and shell-command stages go on. You get one message per outage and project; `koi get tickets --queue` and `koi describe T-x` say until when koi waits, and `koi resume --force` tries again at once. A usage limit, a missing login and a certificate problem are no outage.
- **Start at login (Linux):** `koi create service` writes a systemd user unit (`~/.config/systemd/user/koi.service`) that runs `python -m koi up`, enables it and starts it (`--no-start` only enables). `koi get service` shows enabled/active (exit 1 if not running); `koi delete service` removes it. The unit contains only your `PATH` (so `claude`, `docker` and `git` are found) and `KOI_HOME` if set, never secrets (those stay in `~/.koi/config/*.env`); run `koi create service` again if your PATH or tools change (it restarts a running service so the change applies; with `--no-start` run `systemctl --user restart koi` yourself). Run `loginctl enable-linger $USER` to start at boot without logging in. Logs: `journalctl --user -u koi`. `koi down` stops it cleanly and systemd does not restart it; stop it for good with `koi delete service`. If you started `koi up` by hand, `koi create service` only enables the unit: run `koi down` first, then `systemctl --user start koi`.
- **Self-update:** with `git.self_update: true` (only for koi's own repo), koi fast-forwards its checkout after a merge. With separate work and release branches (dev/main) a merge does not restart koi; a successful release does, provided koi's checkout is on the release branch (otherwise koi says so and leaves it). It checks that the new code imports and runs it read-only against your real `~/.koi` (hidden `koi smoke`: `koi.yaml` and every project the running koi loaded must still load), then restarts itself. If the smoke test fails, koi does not restart: it notifies you once per update and keeps running the old version until a fix is merged (or you restart it by hand). Running agents keep going.

### The model a build starts on

| `models.quality_bias` | small | medium, normal | medium, sensitive |
| --- | --- | --- | --- |
| `quality` | medium tier | large tier | large tier |
| `balanced` (default) | medium tier | medium tier | large tier |
| `cost` | medium tier | medium tier | medium tier |

**What sensitive means:** a mistake in this change could do harm that undoing the code does not repair: lost or damaged data, leaked secrets or personal data, wrong access, lost money, or something public or in production. Otherwise the ticket is normal. Touching such an area is not enough: the change itself must be able to do the harm, and when no harm can be named, it is normal.

| Project | Sensitive | Normal |
| --- | --- | --- |
| Web shop | changes how a payment is charged (customers pay twice) | changes the text on the checkout button |
| Phone app | changes how the saved data is converted on update (users lose their entries) | adds a dark theme to the account screen |
| Command line tool | changes what `clean` deletes (it may delete files of the user) | adds a `--json` option to a listing |

- The agent that rates a ticket names the harm in `risk_reason`, one short sentence, in `result.json` or in the front matter of a split ticket. `sensitive` without a reason counts as normal, and the ticket's log says so (also for a role prompt of your own that gives none). `koi describe T-3` and the ticket view of the dashboard show the reason.
- Risk is not size: a small sensitive ticket stays small and starts on the medium tier. Each part of a split ticket is rated on its own.
- A case of your own project is a [house rule](roles.md#house-rules), not a setting: `koi create rule invoices "Changes to invoices are sensitive."`
- A ticket rated sensitive before reasons existed keeps its rating until an agent rates it again.
- A ticket without a size counts as medium, one without a risk as normal. The risk counts when a run starts: a ticket the builder rates sensitive during its first run gets the large tier from its next build on.
- Reviews of medium tickets run on the large tier only with `quality`; otherwise on the medium tier, or cheaper once learned.
- This is the start: learning can pick another tier for work that is not lifted, and repeated failures move a run up.
- Until T-648 the default was `quality`. To go back: `koi set config models.quality_bias quality`.

### Trying the medium model on lifted builds

This only happens with `models.quality_bias: quality`. There every medium build runs on the strongest model, so koi would never find out whether the medium one is good enough. A small share of these builds therefore tries it, about one in ten. `koi describe T-3` shows it as `explore: sonnet instead of opus (95%, n=20) to gather data`.

- **Which builds:** only the first build of a medium ticket with normal risk, once the strongest model has 5 judged builds. Never sensitive, small or large tickets, reviews, retries, new plans, rebases, tickets with a fixed model, or a tool without three different models.
- **If it is not good enough:** when the build is sent back or fails, the strongest model takes over, also when the review found only small things.
- **When it ends:** once the medium model has 5 judged builds of this kind. koi then stays on the strongest model and never switches by itself; `koi get models` compares both by the cost of the whole ticket and names the command to switch.
- **Turn it off:** `koi set config models.quality_bias balanced` (only `quality` tries the medium model this way).

## When an agent asks you

Agents decide by themselves and write down why. An agent stops with a question only when a person must decide: money, security, legal, privacy, irreversible or public actions. Only that ticket goes to Needs you (`needs_human`, one notification, no timeout); all other tickets go on. Any other question of an agent goes back to planning, not to you.

**How to answer:** write in the card in **Needs you** or on the ticket ([dashboard.md](dashboard.md)), or run `koi answer T-123 "yes, delete it"`. The ticket goes on and the next agent reads your answer as a note. If it asked several questions, answer all of them in one text. `koi retry` without a note tells the agent nothing, and it will usually ask again. `koi get todo` lists the questions with the command.

## Idle jobs

Idle jobs are free housekeeping (no AI tokens) that koi runs when nothing better is going on (`src/koi/jobs.py`). Each job has a trigger: `paused` (koi is waiting for tokens), `idle` (no agent running and nothing to start) `every N hours` or `asked` (once, after your yes), and a maximum duration. At most one job runs at a time per project, and, except where noted below, never while an agent run is active there. A `paused`/`idle` job waits at least its `every_hours` (default 1 h) between runs. A job that fails, raises or runs too long is recorded and never stops koi. Each result is an event `<name>: ok|failed: <result>`, and the state is kept in the project store under `job:<name>`. Nine jobs ship: `selfcheck` (the board loads), `project_tools` ([tools you approved for the agent image](project-tools.md)), which also runs beside agents, cannot be started by hand and ignores `jobs.disabled`, `image_rebuild` (a stale agent image), `image_refresh` (the agent image during a usage pause, [at most once a day](executors.md#during-a-usage-pause)), which also runs beside agents, the daily `image_need` ([language versions the agent image lacks](getting-started.md#an-agent-image-with-the-projects-versions)), which also runs beside agents, the daily `run_cleanup` ([old run folders](storage.md#how-long-run-folders-stay)), which also runs beside agents, the daily `home_cleanup` ([Docker, old branches, databases, log](storage.md#cleaning-up-koi-docker-and-old-branches)), the daily `backup` ([settings, boards and brains](storage.md#backups)), which also runs beside agents, and the weekly `tool_update` ([new agent tool versions](executors.md#tool-versions)), which also runs beside agents and sends a few tiny prompts; more plug in with `jobs.register`. Turn jobs off with `jobs.disabled: [name]` (for every project under `defaults:` in `config/koi.yaml`; a project's own list replaces it, so `[]` turns all of them on there). Old config files without a `jobs:` section keep working. `koi get jobs` shows each job's schedule, last run, next run and result; `koi run job NAME` runs one now (exit 1 for an unknown or disabled job, while an agent is active, or when the job fails). `koi run job` refuses routines that are not safe to start by hand.

## Workflow presets: default and design

Set `workflow: <name>` in a project's config, or run `koi set workflow NAME`; `koi get workflow` lists the stages and calls a list of your own `custom`. For other steps, write [your own stages and roles](#your-own-stages-and-roles).

- `default` (also used when a project has no `workflow:`): one `builder` session takes a ticket from idea to a checked branch (it plans, builds, runs the product and checks its own work), a cheap diff-only review on the small model follows (turn cap learned from past reviews), then merge. An idea that is too big is split by the builder; split parts are built by the builder, or by `uiux` when the part says so (those parts follow the `uiux` role, without the builder). A rejected review sends the ticket back to the builder on the same branch, where it is not split again. No separate test step runs: `commands.verify` on the merged code guards the merge.
- `design`: `default`, and design work waits for your OK after the review, before it merges (an [approval gate](#approval-gates) with `when: design`). Other tickets merge as in `default`.

## The pipeline as data

- `workflow:` (per project, optional) defines the pipeline as data: a preset name (`default`, `design`; see [workflow presets](#workflow-presets-default-and-design)) or a list of stages (`id`, `title`, `kind` agent\|human\|automatic\|approve, `roles`, `model`, `tools`, `tool`, `command`, `max_turns`, `on_pass`, `on_fail`, `max_loops`, `mcp`, and for `approve` stages `when` and `checklist`, see [approval gates](#approval-gates)). Without the key you get `default` (one builder session and a diff review); other steps are a stage list of your own ([example](#your-own-stages-and-roles)). An invalid workflow (duplicate ids, unknown kind or target, unreachable stage, no `done` stage, a loop without `max_loops`) fails the config load with every error listed. The engine runs tickets through it: a stage's first role picks the run (several roles are combined into one prompt), `model`/`tools`/`max_turns` override the role's, `on_pass`/`on_fail` decide where a ticket goes next, a `human` stage waits for you (write `tool: human` as shorthand for `kind: human`: no run, the ticket sits in the column until you move it; combining it with `kind: agent`/another kind or a `command` is an error), and passing into `done` with a branch goes through the normal merge flow. Failing back to a coding stage is a bounce (after 3 bounces, a re-plan); any other loop is limited by the failing stage's `max_loops`, after which the ticket needs you. A custom role's `verdict` in `result.json` (`approve`/`pass`, or anything else to fail) decides pass or fail. `koi get workflow` prints the stages (id, title, kind, roles, `on_pass`/`on_fail`, model, tool) and the validation result (exit 1 when invalid); `koi set workflow NAME` writes a preset name; `koi edit workflow` opens the stages in `$VISUAL`/`$EDITOR` and checks them with the same rules before saving, so an invalid edit changes nothing. Saving a list rewrites the `workflow:` block, so comments inside that block are lost (other keys keep theirs). If a stage that tickets sit in would disappear, the command refuses unless `--move-to STAGE` names a stage that stays; the tickets then move (a paused ticket returning to that stage follows too). It also refuses while the engine runs one of those tickets, so retry after the run ends.
- **Command stages (no AI):** a stage with `tool: command` and `command: "<shell>"` runs that command with bash in the run's `repo/` checkout, inside the same sandbox and with the same environment an agent run gets (no extra secrets), and passes on exit code 0, else follows `on_fail`. It needs no `roles`. Output goes to `out/stdout.log`, the exit code to `out/exit_code`, and the handoff (at most 40 lines: command, exit code, tail of the output) is added to the ticket. A command stage costs nothing: koi records `$0` and does not consult the usage or API budget for it (it still counts against `billing.max_parallel`). A usage or budget pause waits only for AI stages: command stages, merges, `verify_command`, releases and issue sync keep going; only a pause by you (`koi pause`, `/stop`) stops them too. `command` is a stage setting only, not a project `tool`. Example: `- {id: lint, tool: command, command: "ruff check .", on_pass: review, on_fail: in_progress}`.

## Your own stages and roles

A workflow can be a list of stages, and a stage can run a role you write yourself. This example plans first and has a tester of its own: my-planner → builder → reviewer → my-tester → merge.

`my-planner.md`:

```markdown
# Role: my planner

You plan one ticket. You do not change code.

1. Read the ticket and the parts of the repository it touches.
2. Write the plan to `out/handoff.md`: the approach, the files to change, a checklist, how to test.

Finish with `result.json`: `{"status": "success", "summary": "one sentence"}`
```

`my-tester.md`:

```markdown
# Role: my tester

You test one change that is already built and reviewed. You do not change code.

1. Read the ticket and the handoffs, and look at the change with `git log` and `git diff`.
2. Run the related tests, then use the product the way a user would.
3. Write what you ran and what you saw to `out/handoff.md`. When something fails, say how to repeat it.

Finish with `result.json`: `{"status": "success", "verdict": "pass", "summary": "one sentence"}`, or `"verdict": "fail"` to send the ticket back.
```

`wf.yaml`:

```yaml
- id: backlog
  title: Ideas
  roles: [my-planner]
- id: planned
  title: Ready
  kind: automatic
- id: in_progress
  title: Building
  roles: [builder]
- id: review
  title: Review
  roles: [reviewer]
  on_fail: in_progress
- id: testing
  title: Testing
  roles: [my-tester]
  on_fail: in_progress
- id: ready_to_merge
  title: Merging
  kind: human
  on_fail: in_progress
- id: done
  title: Done
  kind: automatic
```

Save the roles first, because a stage list that names an unknown role is refused:

```sh
koi set role my-planner --from my-planner.md
koi set role my-tester --from my-tester.md
koi set workflow --from wf.yaml --dry-run   # the steps before and after; saves nothing
koi set workflow --from wf.yaml
```

- **By talking:** tell kAI "add a tester after the review"; it shows the steps before and after and [asks before it saves](kai.md#change-the-workflow).
- **Saving:** an invalid list or an unknown role changes nothing (exit 1, with every error). Removing a stage that has tickets needs `--move-to STAGE`: they move, each with a log line. koi refuses while it runs one of them. The same steps again change nothing: a preset stays a preset.
- **One stage:** `koi set workflow --stage ID tool=NAME mcp=A,B` changes its agent tool (`tool=default`: the project's) and its MCP servers (the whole list; `mcp=` clears it). A server that writes outside the repository needs your yes for each stage: koi asks, or `--approve`. A preset is then written out as its list of stages, and comments inside the workflow block are lost.
- **Order:** without `on_pass` a stage goes on to the next one in the list; without `on_fail` a failure waits for you. All keys: [the pipeline as data](#the-pipeline-as-data). `koi get workflow -o yaml` prints the stages in use as a start for your own, and `koi edit workflow` opens them in your editor.
- **Result:** a run of your own role passes, unless its `result.json` has a `verdict` other than `pass` or `approve`: then the ticket goes to `on_fail`. Its `out/handoff.md` goes to the next agent.
- **Code:** only `builder` and `uiux` write code, so a stage that writes code uses one of them, with your own prompt if you like (`koi set role builder --from my-builder.md`). koi drops what a role of your own changes in the repository; a role you call `programmer` is such a role too. A ticket that no `builder` or `uiux` worked on has nothing to merge: after its last stage it is done.
- **Role of a ticket:** `role:` on a ticket picks who runs in the stages that write code: `uiux`, or `programmer` for the builder (so does `auto`, when nobody chose).
- **Limits:** your own role may read and write files and run any shell command, on the medium model, with at least 60 turns per run (the floor of the learned cap; a stage's `max_turns` sets it exactly). Change the tools and the model under `roles.<name>` (`tools`, `model`) in the project's config, or per stage. How many agents run at once is `billing.max_parallel`, whatever their roles.

## Approval gates

A stage of `kind: approve` holds a ticket until a person says OK. Use it for what no agent can check, such as a design on a real phone:

```yaml
- id: approve
  title: Your OK
  kind: approve
  when: design            # all (default) | design
  checklist:              # optional, shown with the question
    - Open it on a real phone
    - Try it on a real phone
  on_pass: ready_to_merge
  on_fail: in_progress    # where your answer goes; default in_progress, must be a stage with a coding role
```

- **Who is asked about:** `when: design` asks only about design work: tickets with the role `uiux` (also when it was only one of the roles that built it), and tickets whose coding agent wrote `"design": true` in its `result.json` because their aim is to change how a user interface looks. koi keeps that mark as `design: true` in the ticket; it is needed because the builder takes ideas that nobody gave a role. Screenshots in the proof or changed UI files are no reason to ask. Every other ticket goes on; `koi describe T-12` and the ticket's log say why it was not asked about. Once koi has asked about a ticket, later changes by an agent need your OK too, except those named under *What an OK covers*.
- **The question** has an id (`G1`, `G2`, …). koi records it once, also after a restart, and it has no timeout.
- **Answering it:** in the terminal (also in kAI):
  - `koi get todo` lists open gates first; `koi describe todo T-12 G1` prints the checklist, the branch and the paths of the latest screenshots, with "12 of 72 pictures" when koi did not keep them all.
  - `koi approve T-12 G1` says OK: the ticket goes on to `on_pass`. Merging, `ships_with` and `git.auto_merge` work as usual.
  - `koi answer T-12 "make the title smaller"` sends it back to `on_fail` with your text as a handoff. That is feedback, not a failure: no bounce, no failed attempt, no mark against the model. koi asks again after the fix.
  - A running koi acts on the decision at its next tick. `koi describe` shows `waits for your OK since …`; `koi status` and `koi get tickets` show `! OK` and `! you: OK`.
- `koi set T-12 status=done` refuses while a gate is open: they would skip the gate and the merge.
- **What an OK covers:** the work you saw. If an agent works on the ticket again later (a merge conflict or a failed check sent back), koi compares the ticket's own changes at your OK with those now; what only came in from the work branch does not count.
  - The OK stays, and the ticket goes on by itself, when nothing differs or only tests and docs do. Tests are known by their folder (`tests/`, `__tests__/`, …) or name (`test_*`, `*.spec.*`, …). Docs are prose files in the top `docs/` folder, READMEs and changelogs, and files such as `CONTRIBUTING.md` at the root. `koi describe T-12` and the ticket's log say that the OK was kept and why.
  - koi asks again after any other change: a UI file (also a page inside `docs/`), other code, prose elsewhere (it may be a page or a prompt), or when it cannot compare (for example with git before 2.38, or an OK from before this version). The new question says in one line what changed since your last OK.
  - If you answered with a change instead of an OK, koi always asks again after the fix.
  - A conflict solved by koi's conflict resolver does not ask again by itself.
- Moving the ticket by hand to another stage (`koi set T-12 status=S`, `koi retry T-12`) closes the open question. `koi pause T-12` keeps it.
- Hotfix tickets wait at the gate too. Agents cannot give the OK.
- The stage has no agent, so `roles`, `tool`, `command`, `mcp` and `skills` are errors there. `ready_to_merge` and the statuses koi uses itself cannot be approve stages.
- The question is in the ticket's front matter (`gate`). `kind: human` is different: a column without a question, which you move the ticket out of yourself.

You can also approve or answer in the dashboard, under **Needs you** or in the ticket view, with the screenshots next to the buttons ([dashboard](dashboard.md)).

## Stage names

Stage names are one set everywhere (board, `koi status`, `koi get workflow`): Ideas (`backlog`, waiting for the builder), Ready (`planned`, waiting for a free agent slot), Building, Review, Testing, Your OK (`approve`, only in workflows with an [approval gate](workflow.md#approval-gates)), Merging (`ready_to_merge`), Done (merged); side lanes Needs you, Paused and Dropped (`dropped`: [will not be done](tickets.md#dropping-a-ticket), hidden unless asked for). A ticket the builder splits is `split` (lane **Split**, shown only when used) and is never scheduled: `koi status` and the board's Split column show each split idea with `1 of 2 done`, the drawer also names its parts, and koi moves it to `done`, once, when every child is `done` or `dropped` (to `dropped` when all of them were; a child in `needs_human` keeps it open). Parents already `done` from older splits stay as they are. Ids and existing `workflow:` configs and ticket files are unchanged. `koi get workflow` prints the stages of a project.

## Pacing the usage windows

With a Claude subscription, `billing.pace: even` spreads the 5-hour session and the week (`session` or `week`: only that one). koi stops at your line, `100% - billing.reserve_for_me`, so the even pace ends there (T-588). Both settings are for the whole computer, not per project ([settings](settings.md#changing-settings)):

```text
even pace = share of the window passed × line        (half of the week at the line 70 = 35%)
ahead     = used - even pace
```

koi runs all agents up to a few points ahead, 1 agent a little further, and beyond that it waits: 5 and 10 points for the week, 10 and 30 for the session. These numbers are fixed (`src/koi/fixed_values.py`, `src/koi/pacing.py`). **This allowance is never more than half of the points left between the even pace and the line** (the full-speed part shrinks with it). At the start of a window it has its whole size, with a low line at most half of the line. Towards the reset it goes to nothing, so a koi that always works at the edge reaches the line only in the last few percent of the window.

| week, line 90 | even pace | full speed up to | 1 agent up to |
|---|---|---|---|
| start | 0% | 5% | 10% |
| half | 45% | 50% | 55% |
| 90% passed | 81% | 83% | 85.5% |
| reset | 90% | 90% | 90% |

After a pause koi goes on when usage is 2 points under the 1-agent limit, or on the even pace when the limit is smaller than that. The resume time shown is that moment, and it is not fixed: while koi waits, the pause sentence, the resume time and the usage table come from the same, newest reading, so the time can move earlier or later (no new message). A pause after a refused run never ends earlier because `/usage` says less (it lags behind). A new `reserve_for_me` counts at once, also in the middle of a window or a pause. The rule is in `src/koi/pacing.py` (`Pace`); every surface shows its numbers, in whole points ("ahead" is used minus even pace as both are shown).

## Reports: cost, models, digest

Free, no AI. They show the top 10 rows; `-a` shows all.

The cost period is `all` (the default: since the first run of the project), `today`, `week` (the last 7 days) or `month`. The first line names it, e.g. `Period: month, since 2027-01-01`. A day and a month start at local midnight on the machine koi runs on, also for the spending caps (`billing.per_day_usd`, `billing.per_month_usd`, `tool_limits.<tool>.runs_per_day`). The numbers follow the period, also "Per ticket" (the done tickets with runs in it, and their cost in it). Three parts cannot, and say so: tokens read per run (always the last 7 days and the 7 before), and the damage and pipeline tables (the tickets with runs in the period, each over its whole history).

- `koi get cost [today|week|month|all]`: spend per role, the most expensive tickets and runs, the opus runs by cause, merge conflicts with their cost, an MCP estimate, tokens per run with and without the brain, and the [damage](roles.md#damage-what-a-change-broke-besides-its-job).
- `koi get cost [period] --overhead`: what working with several agents costs on top: tokens, cache-read share and turns per ticket and stage, turns before the first edit, split against unsplit tickets, verify minutes saved by reusing a check, tickets that shared files at the same time, and the pipelines (below).
- `koi get models [ROLE]`: the model per role and size with its reason, success rate and judged runs. `-a` adds what `models.quality_bias` is expected to cost per week (`~` = from runs of other sizes), the learned scores, damage per model, effort levels, medium builds by the model that started them, and escalations. koi names the command for a cheaper choice and never switches by itself.
- `koi get digest`: what merged since the last digest (else the last 24 h), what needs you, what comes next, and a forecast for the week. `get` changes nothing; `koi run digest` prints the same and starts the next digest from now. koi also records one when it pauses for usage and daily after 08:00 local time.
- `koi get usage`: your windows as [bars](glance-more.md#koi-get-usage). While koi is paused or slowed down, one line above them says why (a pause also until when) and a window that holds koi shows when it starts again; below are the settings that change it (values of per-project settings only with a project). `--full` adds Claude's own text.

### Your tickets first while usage is tight

While the session or the week is ahead of its even pace (koi is slowed or paused by `billing.pace`), your tickets go before the ones koi filed itself (`requested_by: koi`, title `koi-autogenerated: …`), in every project on that subscription (T-646):

- **One of your tickets can start:** no ticket koi filed itself starts, not even a bug or one of a higher priority.
- **Only koi's own tickets are ready:** while the week is ahead they wait too, so the week catches up for your work. While only the session is ahead they run. A run on another AI tool does not use the week, so it does not wait here.
- **Not held back:** priority 1 (failing tests, release blockers), hotfixes, a ticket you raised (a more urgent priority), approved or moved yourself (and the parts of such a ticket; all of these count as yours), work already begun (review, fixes, merge), and a ticket that one of these or one of yours depends on or ships with.

The ticket says `your tickets first while usage is tight`, short `after yours`. To start one anyway, raise it: `koi set T-3 priority=2`. The wait ends by itself when usage is back on pace, at the latest when the window resets, because a new window starts at 0% (session 5 hours, week 7 days); then the normal order counts again. There is no setting for it. With API billing or `billing.pace: burst` nothing changes.

### Compare pipelines

`koi get cost --overhead` shows a table per pipeline: tickets, $/ticket, runs/ticket, bounces, docs bounces, replans (averages per ticket) and reverts (total).

- A ticket records its `pipeline` (the workflow name, `custom` for a stage list) at its first run and keeps it, also when that name no longer exists. Tickets without the label count as `unlabelled`.
- Only `done` tickets with a run in the period count, with the cost of all their runs. A split parent and its parts are one ticket, in the parent's pipeline.
- A revert is a commit on the work branch whose subject starts with `Revert "T-xxx` (what `git revert` writes). If the repo or branch cannot be read, reverts show `n/a`.
