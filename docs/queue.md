# Queue reasons (T-329)

Every rule that **orders, holds, skips or limits a start** records a structured reason for the tick it applies.
At the end of each tick koi builds a **queue snapshot** from those reasons and saves it in the project's store
under key `queue` (JSON). Plain code, no AI. Later tickets add merge-side reasons, `koi ls --queue` / `/api/queue` and
the dashboard on top of it.

## Reason fields (`koi.queue.Reason`)

| field | meaning |
| --- | --- |
| `code` | short id, e.g. `role_limit` (see table); `status:<status>` for a ticket in a status koi does not start |
| `text` | one plain sentence |
| `tickets` | tickets it holds; empty = global (holds every ticket) |
| `blocks` | `start`, `merge` or `release` |
| `clears_when` | plain text, may be empty |
| `stage` | workflow status it holds the flow before (pipeline gate icon), or null |
| `data` | extra facts (holders, deps, ...) |

`to_dict()` also adds `title`, `group` and `icon` from the `CODES` registry and `short`, the short word of `glance.word` (missing in snapshots of an older koi). An unknown code is fine: `queue.info`
returns a generic entry, never an error.

## Snapshot

`{"ts", "now": {"agents_used", "agents_max", "work", "limit", "changes_at"}, "stages": [{status, count, gates}],
"running", "next", "waiting", "unexplained", "release", "merge_queue"}`. Entries have `id, title, status, role, rank, tags, key, lost_to,
reasons`. `key` holds the named parts of the scheduler sort key (bug, priority, depth, overlap, number);
`lost_to` names the first part where the ticket lost to the one ranked above it. `running` is described below. `waiting` is grouped by the first reason code.
`unexplained` lists tickets in an active status that are neither running nor started this tick and have no
reason: it must stay empty (`tests/test_queue_contract.py`). Every `ready_to_merge` ticket must also have a reason with `blocks: merge` (T-330). `release` lists the
global reasons with `blocks: release`.

### What runs now (T-441)

`Engine.activities` (`src/koi/engine_parts/activity.py`) is the one list of what koi works on: agent runs, and work
without AI. `running` in the snapshot is that list, and `koi ls --queue`, the notes of `koi ls` and `koi status`, the
dashboard's Queue tab, the ticket view and the badge on the board cards all read it from there.

Work without AI has one label everywhere: `full tests · no AI · 4 min` (`activities.label`; the terminal and the browser
add the time from `since`). A ticket that waits has one too, `waiting · paced` or `waiting for a free slot`
(`queue_places.waits`, words of [glance.md](glance.md)), so a card without a tag never means "unknown".

Each entry also has `ticket` (null for work that belongs to no ticket, whose `id` is then a name such as `deploy-dev`),
`role` (the kind), `doing` (the plain words), `label` (`doing` with `no AI`; null for an agent), `ai`, `model`, `since` and `activity` (tickets that ship together have
one entry each with the same `activity`: one merge). `now.work` counts the work without AI per kind, e.g.
`{"check": 1, "merge": 1}`; `now.agents_used` counts AI agents only.

| kind | what runs | card says |
| --- | --- | --- |
| an agent's role | an AI run | role and model |
| the stage's id | a [command stage](workflow.md) of the workflow, whatever its name | command stage: the id |
| `check` | the full check | full tests |
| `merge` | conflict rules, the tests of a merge or hotfix, the push | resolving conflicts (rules), merge tests, merging |
| `refresh` | the work branch is merged into the ticket's branch | refreshing branch |
| `deploy` | a deploy from `commands.deploy` or its health check; no ticket | - |
| `job` | an idle job such as `image_rebuild`; no ticket | - |
| `sweep`, `mcp check` | a test sweep, a check of an MCP server; no ticket | - |

A background job of a new type shows up by itself, with the first part of its key as its kind and its words. Work that waits for a free
background worker is not listed. A command stage counts as work, not as an agent, but it still takes an agent slot, so
all slots can be busy with fewer agents than `agents_max`. A push and most idle jobs block koi's loop, so koi updates
`running` when they start and end; everything else is as of the last tick.

### Merge queue (T-446)

`merge_queue` lists the tickets in line for the full check and the merge, in order: every `ready_to_merge` ticket and
every `testing` ticket whose full check is pending. Each entry is `{pos, id, title, stage, text, blocked_by}`:

- `pos` counts from 1; `text` is the ticket's recorded reason; `blocked_by` lists the tickets it waits for (same files,
  `ships_with` partners, or the merge in the lane). The first `waiting_check` entry with an empty `blocked_by` is
  the next check koi starts (one in a short wait after a failed try, `check_retry`, is skipped until the wait ends).
- `stage`, first in line first: `landing`, `merging`, `checking`, `waiting_merge`, `waiting_check`. Inside a stage:
  bugs and hotfixes, then priority, then ticket number. Waiting merges use the merge order (`merge_queue.merge_rank`):
  resolver budget spent first, conflicted after clean. Only a merge already parked for a conflict counts as conflicted
  here, and ping-pong pairs are not paired up, so such a merge can land later than its number says.

The supervisor builds the list (`koi.merge_queue.build`); the CLI and the dashboard only show it. A snapshot written by an
older koi has no `merge_queue`: readers then show no such section.

## Reading the snapshot (T-331)

`koi ls --queue [-p project]` prints it in short words ([glance.md](glance.md#koi-ls---queue)): one first line with the agent
slots, the work without AI and the global reason (`agents ■□ 1/2  1 check  slow: session pace`), then `RUNNING`,
`MERGING` (the merge queue in order: what runs now with its word, then the other ids), `NEXT` (place and id) and one row
per wait word (`WAITS FOR`, count, tickets and, from 100 columns, `STARTS WHEN`). Empty sections are left out. Sentences,
numbers and settings are in `koi why T-x`. `koi ls --queue --json` prints the stored snapshot unchanged. Before the first tick it says
`No queue yet`. `GET /api/queue?project=<n>` returns `{"queue": <snapshot or null>}` (`project` may be left out
when koi has one project). An unknown code shows its plain `text`.

## Dashboard (T-332)

Board place → **Queue** tab (next to Board and Dependencies) renders `/api/queue`: the Now sentence,
a pipeline strip (one chip per stage with its count; a gate icon and short text where a rule holds the flow), then
RUNNING NOW, MERGE QUEUE (position, stage and what the ticket waits for; T-446), NEXT UP (rank + tags) and WAITING grouped by reason code with "starts when ...". Click a row for
the ordering rule, its key parts, `lost_to` and all its reasons. Home shows what runs and the first 3
tickets of NEXT UP for the selected project. Known codes get a nicer
icon and title from a small map in `src/koi/web/static/js/queue.js` (`Q_CODES`); an unknown code shows the server icon (or a bullet)
and the reason's own text. All server text goes in as text nodes.

## Which limit is named (T-410)

`src/koi/limit_reasons.py` words every limit, always with its current numbers and the config key that changes it, and
`limit_reasons.summary` picks the main one. `koi status` and Telegram's `/status` show its short word; `koi ls --queue`, the
dashboard's speed sentence and its queue all read it, so they name the same cause in one short headline (T-377,
`src/koi/reason.py`): `3 of 5 agents: role limits, 5 tickets wait.` The numbers and the setting, `Role limits: planner 1/1,
programmer 2/2 (roles.<role>.max_parallel)`, are in `koi why`, `now.limit.detail` and the dashboard's speed details.

- `now.limit` is the global reason (a pause, Docker), else a full agent total, else an AI service that does not answer
  (`ai_outage`; `now.changes_at` is then the time of the next try), else the main limit while agents are free.
  `now.limit.text` is the headline; `now.limit.detail` (limits only) keeps the long text.
- The limit that holds the most tickets leads. `plan_ahead` and `check_slot` lead only when nothing else holds a ticket.
- A failed start (`start_retry`) is no limit: it is listed under `WAITS FOR` only, and Telegram says `0 of 5 agents: 1 ready ticket waits. See koi ls.` (`koi status`: `0/5 waiting`)
- Each `waiting` group has a `summary` with the numbers of its limit, or null when its code is no numbered limit.
- `now.agents_used` counts agents only; `now.work` counts the rest.
- `state.json` carries the same facts as `speed.held`; with several projects each number names its project.

## Fair share between projects (T-519)

When `max_agents_total` leaves one free slot and several projects have a ready ticket of equal bug flag, priority and
place in their queue, the projects take the slot in turn: the one whose last start is longest ago goes first. A
project that never started goes before any that did, and the registered order decides only between those. Bugs and
priority still go first, and a project that cannot start (its own limit, paused, no ticket) does not hold up the others.
The order of last starts lives in the supervisor's memory (`supervisor_parts/fairness.py`); after a restart it begins
anew. Shell commands, other tools and fallback runs count as starts too. There is no setting for it.

## Adding a rule

Where your rule holds or skips a start, call `self._hold(code, text, tid, clears_when=..., stage=...)` next to
the existing `_decide(...)` (the decisions feed is separate and unchanged). Add the code to `queue.CODES` for a
title and icon (optional). A rule that forgets to explain itself shows up as `unexplained`.

## Known codes

| code | holds |
| --- | --- |
| `paused` | koi is paused (global) |
| `docker_gate` | Docker is down (global) |
| `usage_gate` | "Paused for usage" (T-365): the one pause sentence from `src/koi/pause.py`, e.g. `Paused: week usage ahead of pace. Resuming Sun 14:55.` (T-377: one short headline, the same text as `koi status` and the dashboard; the numbers are in `koi usage`). Also one global reason (no ticket), so `now.limit.text` and `koi ls --queue` line 1 carry it. Stays right after a restart (the cause is stored as `pause_info`). When its time is up and the budget still has no room, the pause goes on quietly with a new end; a pacing pause ends only `billing.pace_resume_margin` points under the limit (T-326). In a project that also uses other tools the sentence names the tool whose gate it is: `Paused: Claude week usage ahead of pace. ...`, long form `Paused by Claude week pacing (...)`; those other tools go on and never get this reason (T-432) |
| `tool_gate` | a tool other than claude (codex, copilot, gemini, local-ai) reached its own cap; the text starts with its name, e.g. `codex: 20 runs today, limit 20 (tool_limits.codex.runs_per_day)` |
| `ai_outage` | the AI service of the ticket's tool did not answer the last run; `clears_when` is the time of the next try (`data`: `tool`, `until`). Only runs of that tool wait; see [workflow.md](workflow.md) (T-516) |
| `agents_total` | `max_agents_total` reached across projects |
| `no_slot` | all `billing.max_parallel` agents in use (never used while a slot is free) |
| `usage_slow` | the usage or API budget allows fewer agents than `billing.max_parallel` right now, and they are all in use |
| `role_limit` | the role's limit reached (`roles.<role>.max_parallel`) |
| `mcp_wait` | an MCP server of its stage is being checked or is down |
| `start_retry` | the start itself did not work; koi tries again next tick |
| `resolver_reserved` | the free slot is kept for the conflict resolver |
| `wip_full` | more than `limits.max_merging` tickets in Merging |
| `depends_on` | open `depends_on` tickets |
| `plan_ahead` | enough tickets planned ahead |
| `same_files` | `limits.max_same_file` tickets already hold a file it touches; `text` names the file and the ticket, e.g. `src/a.py (T-003 has it first)` (`data`: `files`, `holders`, `cap`) |
| `pingpong` | files of a pair that conflicted twice |
| `image_rebuild` | the agent image is being rebuilt |
| `ticket_budget` | the per-ticket budget is used up |
| `check_running` | the full check runs in the background |
| `check_slot` | all `limits.max_checks` full checks in use; `text` names the tickets that hold them |
| `check_lane` | its full check waits for a merge or check that changes the same files |
| `check_waiting` | nothing else holds its full check, it starts when its turn comes (e.g. its branch is being updated); `text` has its number in the merge queue |
| `check_retry` | its full check starts again shortly (it timed out, or Docker was down) |
| `no_role` | the stage has no agent |
| `approval` | an approve stage waits for your OK; `text` has the gate id and the commands |
| `status:<status>` | e.g. `status:needs_human`: a person must move it on |

### Merge and release codes (T-330)

Derived at the end of the tick from the merge path's state (`Engine._merge_holds`); they never change a merge.
A ticket's merge reasons come in this order of checks.

| code | holds |
| --- | --- |
| `no_branch` | ready to merge but no branch (blocks: merge) |
| `merge_check` | its merge is prepared; the verify command runs in the background |
| `merge_lane` | one lane: another ticket is landing or merging, or a running full check changes the same files (`data.checks`; else `data.waits_for`) |
| `parked_resolver` | conflict; waits for the conflict resolver (`clears_when` has the resolver blocker) |
| `ships_with` | `ships_with` partners are not ready yet (`data.partners`) |
| `auto_merge_off` | `git.auto_merge` is false: needs you to merge |
| `docker_gate` | Docker is down: no merge can start (blocks: merge) |
| `merge_retry` | an earlier attempt did not finish; koi retries next tick |
| `release_wait` | `blocks: release`, global: the release decision is wait (or `git.release` is manual) |
| `release_failed` | `blocks: release`: the last release attempt failed |
| `release_merge_in_flight` | `blocks: release`: a merge is in flight |

Merges also run while koi is paused, so `paused` does not hold a merge (only a parked one: see `clears_when`).

## Times in the queue

Times inside sentences in the API and in `koi ls --queue --json` are UTC timestamps such as `2026-12-22T20:23+00:00`. The dashboard shows them in your browser's timezone; `koi ls --queue` shows the host's local time.

## The speed sentence

Whenever koi runs fewer agents than `max_parallel`, one short headline, `<what>. <when it ends>.` (at most about 80 characters, no nested parentheses), names the one thing that stops or slows koi: `Paused: week usage over 90%. Resuming Tue 19:00.`, `1 of 2 agents: week usage ahead of pace. Full speed when it catches up.`, `1 of 2 agents: 4 tickets wait for files in use.`, `3 of 5 agents: role limits, 5 tickets wait.` or `Paused by you.`. With several causes it names the one that ends last. At full speed it reads `Full speed: 2 of 2 agents.` (never empty); `No ready work` appears only when no ticket is ready. The wording lives in `src/koi/reason.py`, and `koi status`, `koi ls --queue`, `/api/queue`, `/api/overview` (`speed.text`), the dashboard's **why** parts and tooltips use it; Telegram's `/status` shows the short word instead. `koi status` with several projects prints it once, after the projects, as `All projects: …`.

- **Agent counts** cover the whole of koi: every project's `max_parallel` summed (projects on one subscription share its `max_parallel`), capped by `max_agents_total`. A limit on one project or one shared budget only takes that scope's slots away, so with two projects where one is paused by its API budget and the other runs 2 of 2, the detail reads `2 of 4 agents (limit 2)`, not `Pausing`; `max_agents_total` caps only the whole-koi number, so with a total of 3 it reads `2 of 3 agents (limit 2)`.
- **The long sentence** (`speed.detail`) has the numbers, the other window (`also …`), the way back and the setting. The dashboard shows it under **why**, with the `koi config set …` command of each setting that changes it.
- **Gate wording** (long form, for `koi why`): it and the pacing decision record follow what runs now (the gate only limits new starts, running agents are never killed): `Slowed to A of M agents: …`, `Slowing down: R agents running, no new agent starts until N finish (limit now A of M: …)`, `Pausing: the R running agents finish, then koi waits until <time>` or `Paused: …`. R counts the agents running across all projects when they share the subscription budget; an API-budget project counts its own. It is empty at full capacity.
