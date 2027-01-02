# Changelog

## Unreleased

- kAI proposes the project's own tools at setup (a program the repository needs that the agent image lacks, such as Godot, Flutter or LaTeX), with exact steps, and asks before `koi set project-tool`; the build still waits for your yes in Needs you ([docs](docs/kai.md#your-projects-own-tools)) (T-669).

## v1.0.0 (2027-01-02)

- Old `CHANGELOG.md` versions you shorten or rewrite now stay in place at release instead of showing up again in the next release notes; a line added late to an old version still moves to `## Unreleased` (T-689).
- **`get` is short, `describe` is full:** `koi describe release` is gone, use `koi get release --decisions` (`koi get release` now lists the decisions without their input); `koi get role NAME` is now a card (source, stages, model, skills), `--prompt` prints only the prompt for `koi set role NAME --from -`, and `koi describe role NAME` is the card and the full prompt instead of a diff.
- BREAKING: `koi describe cost` is gone, its report is now `koi get cost --overhead`. `koi get cost` has a new period `all`, which is the new default, and names the period in its first line; "Per ticket" follows it. Days and months start at local midnight instead of UTC, also for the spending caps (T-687)
- `koi describe usage` is gone: `koi get usage` now says why koi is paused or slowed down, when it starts again, and which settings change it ([docs](docs/workflow.md)) (T-686).
- An agent that lacks a tool asks for it: `tool_requests` in `result.json` becomes a `PROJECT-TOOLS` row with every step, and one yes declares the tool and builds it. A ticket that cannot go on without the tool is held and goes back to its stage by itself after the build, or without the tool when you refuse it; a failed build keeps it held. Prompts now name the project tools a run has ([docs](docs/roles.md#tools-an-agent-misses)) (T-668).

## v0.14.44 (2027-01-02)
- `koi delete project NAME` takes a project out of koi without a restart. Its settings, board, brain and history are kept (`koi create project NAME --restore` brings them back) unless you add `--purge`, which also removes its containers and its own agent image. The repository is never touched ([docs](docs/cli.md#delete-a-project)) (T-680).

## v0.14.43 (2027-01-02)
- A ticket's text can be changed after it is created: `koi set T-3 note="..."` adds a note for the next agent run without moving the ticket, `koi get T-3 --description` prints the description, and `koi set T-3 --from -` or `koi edit ticket T-3` replace it while no agent has worked on it (the old text is kept) ([docs](docs/tickets.md#the-text-of-a-ticket)). kAI can do all but the editor, after your yes.

## v0.14.42 (2027-01-02)
- `billing.reserve_for_me` and `billing.pace` are now for the whole computer only, so the pause decision, `koi get usage`, `koi status` and the dashboard agree whatever project you ask about, and a change in `koi.yaml` counts without a restart. A value left in a project file no longer counts (`koi doctor` names it): if you kept less than 30% for yourself there, set it again with `koi set config billing.reserve_for_me VALUE`. The agents that all projects run together are capped by the largest `billing.max_parallel`, no longer by that of the project that happened to load first ([docs](docs/settings.md#changing-settings)) (T-685).

## v0.14.41 (2027-01-02)
- `koi get cost` shows, per role, about how many tokens a run read from the project brain and from code and how many notes it opened, for the last 7 days and the 7 before (Claude runs from now on) ([docs](docs/roles.md#project-brain)) (T-684).
- Agents read the project brain through a short generated index, `ctx/brain/Index (generated).md`: one line per area, at most 8,000 bytes, built without AI. The prompts tell them to read it after `Brief.md` and then open only the notes they need ([docs](docs/roles.md#project-brain)) (T-682).

## v0.14.40 (2027-01-02)
- Brain upkeep takes deleted files out of the map notes (only when git shows the deletion and no unmerged branch brings the file back) and names every part of a split file. Links to sub-notes koi replaced itself go; a link to any other missing note stays and is reported as `lost note`, with one ticket for all of them instead of one per link ([docs](docs/roles.md#project-brain)) (T-683).

## v0.14.39 (2027-01-02)
- `risk: sensitive` now means harm that undoing the code does not repair, in any project, and needs a one-sentence reason (`risk_reason`), shown by `koi describe T-3` and the ticket view; without one the ticket counts as normal. Small sensitive tickets stay small, and split parts are rated on their own ([docs](docs/workflow.md#the-model-a-build-starts-on)) (T-670).
- Agents now get every area note of the project brain: `ctx/brain/` holds all `Brief`, `Map` and `Runtimes` notes (before, the first area note was dropped once the index notes passed 24,000 bytes). A run gets only the "needs attention" lines about its ticket's areas and files. The per-area code outlines in `projects/<n>/skeleton/`, which never reached a run, are gone and koi deletes the generated files.

## v0.14.38 (2027-01-01)
- A project tool that is not public can be built into the project's agent image: `files=PATH` gives its install lines your own file or folder, `secrets=NAME` a secret from koi's `.env` files. koi copies the files only after your yes and asks again when one changed; a secret's value is never in the Dockerfile, the build folder, the command line or the output. What an install line itself writes to disk stays in the image ([docs](docs/project-tools.md#tools-that-are-not-public)) (T-665).
- Declared project tools ask in Needs you: one row `PROJECT-TOOLS` shows every step, and after one yes (`koi approve PROJECT-TOOLS` or the dashboard button) the running koi builds the image and uses it for that project, with no further command. Changed steps ask again, a failed build shows the end of its log with "Try again", and dismissing hides the row until the steps change. With the local runner the row only names the tools to install ([docs](docs/project-tools.md#project-tools)) (T-667).
- `docs/settings.md` is half as long: one table with one line per setting, the ones you change most first. MCP servers and project tools have their own pages ([MCP](docs/mcp.md), [project tools](docs/project-tools.md)). A new project's config file holds only what the project chooses; the rest uses the defaults, now also your `defaults:` in `koi.yaml`, which the long file used to override. Existing files are unchanged (T-629).
- Every agent run in a project's own image is told the project tools it was built with (name, check command, note), in all projects, not only the language versions in small-changes projects. With the local runner, `koi doctor` names each declared tool whose check fails on this machine ([docs](docs/settings.md#project-tools)) (T-666).
- A project tool that is not public can be built into the project's agent image: `files=PATH` gives its install lines your own file or folder, `secrets=NAME` a secret from koi's `.env` files. koi copies the files only after your yes and asks again when one changed; a secret's value is never in the Dockerfile, the build folder, the command line or the output. What an install line itself writes to disk stays in the image ([docs](docs/settings.md#tools-that-are-not-public)) (T-665).
- Declared project tools ask in Needs you: one row `PROJECT-TOOLS` shows every step, and after one yes (`koi approve PROJECT-TOOLS` or the dashboard button) the running koi builds the image and uses it for that project, with no further command. Changed steps ask again, a failed build shows the end of its log with "Try again", and dismissing hides the row until the steps change. With the local runner the row only names the tools to install ([docs](docs/settings.md#project-tools)) (T-667).
- A project can declare its own tools: `koi set project-tool NAME install=... check=...`, with `koi get project-tools`, `koi describe project-tool` and `koi delete project-tool` (new key `project_tools` in the project file). koi has no list of allowed tools. It only keeps the declaration: it does not put the tools into the agents' image yet ([docs](docs/project-tools.md#project-tools)) (T-663).

## v0.14.37 (2027-01-01)
- Pond: koi swim in long, calm lines over all their water and turn away before the edge, instead of curling into an "o"; leaving koi no longer cross the words ([docs](docs/dashboard.md#pond)) (T-653).
- One look for all lists: Done tickets have the same card as the others, with softer text, and Summary's Usage, Next, Done today and Released each lie on a white sheet like Needs you; only Now with its koi stays on the open page (T-618).
- `koi run image --for-project` builds the declared project tools into the project's own agent image, next to the language versions. It shows every line first (they run as root and can download anything), builds only after your yes, runs each tool's check in the new image and keeps the old image when one fails; rebuilds keep the tools. A Dockerfile you edited and an image of your own are not changed: koi prints the lines to add ([docs](docs/getting-started.md#an-agent-image-with-the-projects-versions)) (T-664).

- Removed 9 settings and merged 1. **`home_max_gb` is gone: `~/.koi` has no size limit any more**, only `runs.keep_days` deletes old run folders. koi always keeps 7 daily backups (`backup_keep` is gone: with a larger number the older ones are deleted, and `0` no longer turns backups off, `backup` in `jobs.disabled` does). `dashboard_image`, `dashboard_device_days` (30), `sweep.reruns` (3), `sweep.interval_h` (12), `auto_ideas.max_open` (10), `auto_ideas.max_per_day` (5) and `auto_ideas.outcome_streak` (3) now always have their default values. `jobs.enabled: false` becomes `jobs.disabled` with every job in it. Old config files keep loading and are cleaned; koi says what changes for you (T-628).
- Removed 12 settings and merged 1; koi now uses the default values: `brain.max_note_lines`, `brain.max_context_bytes`, `brain.append_only`, `brain.skeleton`, `code.max_unrelated_lines`, `mcp.health_*` (a down MCP server now always makes the ticket wait), `skills.design_guide` and `local.wire_api` (the chat API is gone). `code.max_test_file_lines` is gone: a test file may have twice `code.max_file_lines`. Old config files keep loading and are cleaned; koi says what changes for you.

## v0.14.36 (2027-01-01)
- Nine settings are gone, and some behaviour changes with them. **Fallback:** `fallback_stages` and `fallback_max_complexity` are gone; a set `fallback_tool` now works for every agent stage (before: only the listed ones, none by default), only for small tickets and never for sensitive ones or `command` stages; `fallback_tool: ""` turns it off. **Data:** `runner.mounts_rw` is gone; `mode: rw` in the project's own file is enough, and `rw` from `defaults:` in koi.yaml is always read-only. No mount becomes writable by the update: koi changes old `rw` entries without `mounts_rw: true` to `ro`. **Tool updates:** `runner.tool_check_paid` is gone; koi never pays for a test prompt. **Pacing:** `billing.pace_week_full`, `pace_week_slow`, `pace_resume_margin`, `slow_band` and `warn_at` keep their old defaults as fixed values. Old files keep loading; koi removes the keys, keeps a copy and says what changes for you ([docs](docs/data.md#modes)) (T-626).
- A ticket with work already done that gets an answer, `koi retry` or `koi resume` now shows in Building with a note such as "answered, waits for an agent", and the answer says the work is kept instead of "moved to backlog". Queue order and the next run are as before ([docs](docs/tickets.md#a-ticket-that-comes-back-with-work)) (T-658).

## v0.14.35 (2027-01-01)
- The settings `models.routing`, `models.effort`, `models.learning`, `models.default_complexity`, `models.escalate` and `models.escalate_after` are gone: koi uses its built-in tables with `models.quality_bias` on top, always learns and always moves up after 2 failures. To change a role use `models.quality_bias` or `roles.<role>.model`. `koi get models` no longer suggests effort changes. Old files keep loading; koi removes the keys, keeps a copy and names each value that differs from the built-in one ([docs](docs/workflow.md)) (T-625).
- The Speed box and `koi describe usage` show **koi starts again** as a column of the usage table and no longer repeat the table in sentences ([docs](docs/glance-more.md#the-usage-table)) (T-652).
- The Pond and Summary show a small young koi for each work without AI (merge tests, sweeps, command stages), and the Pond's sentence names it instead of "The pond is quiet."; Summary lists this work for all projects (T-619).

## v0.14.34 (2027-01-01)
- Ten `git` settings are gone. Always on now: early integration, related tests first, removing merged branches, pull requests (still only without `git.auto_merge` and with a token) and asking the small model in unclear release cases. Automatic releases use fixed values: 5 tickets, 24 hours, 3 days, 10 minutes. `git.co_author: off` now does what `git.commit_identity: off` did: koi authors every commit and nobody is credited (before, it did not change who is the author); the mode `koi-author` is gone. Old files keep loading; koi moves `commit_identity: off` to `co_author: off`, keeps a copy and says what changes for you ([docs](docs/roles.md)) (T-624).
- Opening the kAI panel no longer shows a "starting kAI" pop-up over the terminal's last line; the panel says when kAI starts, and failures still pop up (T-651).

## v0.14.33 (2026-12-31)
- Docs: "An existing project" says which second line setup prints for a repository without a GitHub remote (T-642).
- An open dashboard tab moves to the new version after koi updates: it reloads once and comes back to the same place, project and ticket. While you have unsent text, an open dialog or the kAI panel open, a strip says `koi was updated` with a Reload button instead ([docs](docs/dashboard.md#after-koi-updates)) (T-650).

## v0.14.32 (2026-12-31)
- The top bar has one status button (`2 agents working`, `Paused until 11:48 · week pace`); the usage bars are only in the Speed box, the Board's usage line is gone, and `‖` and the `■□` slot squares are gone from the dashboard and the terminal (T-631).

## v0.14.31 (2026-12-31)
- Agents are told to run only the tests related to their change (koi runs the full suite at the merge), also after a rebase or a conflict and in the tickets koi files itself; koi's own tests no longer wait for the disk and run much faster (T-662).

## v0.14.30 (2026-12-31)
- Outside contributions: contributors agree to a contributor agreement once, by adding a file in their first pull request, and a `cla` check on GitHub shows who has not yet ([CONTRIBUTING](CONTRIBUTING.md)) (T-657).
- During a usage pause the sentence and the resume time now follow the newest usage reading, like the table beside them, without a new message; both show "ahead" in whole points (T-659).
- Connecting an existing project no longer creates a `koi/dev` branch or starts releases: tickets start from the project's own branch (the default branch of `origin`, without a remote the checked-out one, or a `dev`/`develop` in use) and end as a pull request or a ready branch, and you release. Pull request texts are written for people who do not know koi and follow the repository's template. A pull request that was squashed or rebased under another title now ends its ticket too, and koi no longer pushes a branch again that was deleted on the remote; when it cannot find the work it asks. A ticket whose local branch was deleted goes on from the copy of the remote, also with auto-merge. A ticket that only roles of your own worked on has no branch to merge and is now done after its last stage. Projects you already have keep their branches and releases ([docs](docs/getting-started.md#an-existing-project)) (T-639).

## v0.14.29 (2026-12-31)
- koi is now licensed under AGPL-3.0-only (before: Apache-2.0; versions up to 0.14.28 stay Apache-2.0). Your projects get no licence from it, and the dashboard, the pairing page and `koi -h` name the source (T-656).

## v0.14.28 (2026-12-31)
- Dashboard: fish labels on the Pond stay close to their own fish (with reduced motion too), one clear set of Pause and Stop buttons, a tinted kAI ground by day, proof frames as high as their pictures, plain stage and model words in the ticket details, the phone toast at the top, space above "Pair a phone" (T-595)
- Fixed: the board no longer has a fade, like a shadow, down its right edge over the last column (T-649).
- On Summary each working agent has its own koi from the pond beside its text, followed by a camera; a click opens what the pond opens ([docs](docs/dashboard.md#summary)) (T-594).
- The settings `roles.<role>.max_parallel` and `roles.<role>.max_turns` are gone: only `billing.max_parallel` and `max_agents_total` limit how many agents run (plus the rules for shared files and merging; still one conflict resolver at a time), and each role's built-in turns are the floor of the learned cap. Old files keep loading; koi removes the keys, keeps a copy and says what changes for you.
- `koi run image --for-project` shows an agent image with the old Java, Python, PHP or Node versions the project needs, builds it after your yes and uses it for this project only; rebuilds and tool updates keep the versions, and Needs you has one row while some are missing ([docs](docs/getting-started.md#an-agent-image-with-the-projects-versions)) (T-641).
- `koi init`, `koi doctor` and kAI say which language versions the project needs (Java, Python, PHP, Node, Ruby, Go), where they read them and which ones the agent image does not have ([docs](docs/getting-started.md#language-versions-the-project-needs)) (T-640).
- In an existing project (`code.small_changes`) tests that already fail on the target branch no longer block a merge: koi compares the failures, sends a ticket back only for new ones, names only those as work, and asks you when it cannot tell ([docs](docs/merging.md#tests-that-already-fail)) (T-637).
- In an existing project (`code.small_changes`) hotfixes and releases are stopped only by new test failures too, a test sweep files a ticket only for failures it did not know (the first one only records), agents are told which tests failed before, and `koi doctor` tells failing tests from a test command that does not start ([docs](docs/merging.md#old-failures-in-releases-hotfixes-sweeps-and-prompts)) (T-638).

## v0.14.27 (2026-12-31)
- While your Claude usage is ahead of its pace, your tickets go first and the ones koi filed itself wait (`your tickets first while usage is tight`); urgent ones, ones you raised or approved and work already begun go on ([docs](docs/workflow.md#your-tickets-first-while-usage-is-tight)) (T-646).
- In an existing project (`code.small_changes`) agents follow the project's own ways and make the smallest change: they no longer demand a changelog, docs or tests the project does not have, create no changelog, and are not asked for follow-up ideas. A `t/` folder at the top of a repository counts as tests ([docs](docs/roles.md#existing-projects)) (T-635).

## v0.14.26 (2026-12-31)
- **The default of `models.quality_bias` changed from `quality` to `balanced`**, and `balanced` now builds sensitive medium tickets on the large tier (Opus); normal medium builds and reviews of medium tickets start on the medium tier (Sonnet). Projects that set a value keep it. To get the old default back: `koi set config models.quality_bias quality` ([docs](docs/workflow.md#the-model-a-build-starts-on)) (T-648).
- Fixed: koi works on old code. A ticket that changes a Latin-1 or CRLF file no longer stops at the review, in a merge or in a release, and koi keeps every byte it did not change. In an existing project (`code.small_changes`) a run that rewrites a whole file's line endings or encoding goes back before review, and long old files get no size note ([docs](docs/workflow.md#how-koi-works-on-its-own)) (T-636).

## v0.14.25 (2026-12-30)
- Fixed: a project with koi installed in a virtualenv inside its own repository no longer counts as koi's own project, so koi's health problems show as alerts there instead of being filed as tickets (T-643).
- `koi init` and `koi create project --repo` recognise a repository that already has code and a history, say `existing project: small changes only`, and turn koi's own ideas and the weekly architecture review off for it; `--changes small|normal` overrules the guess. Setup no longer commits a `.gitattributes` to your repository: only an empty one without commits still gets koi's first commit ([docs](docs/getting-started.md#an-existing-project)) (T-634).

## v0.14.24 (2026-12-30)
- T-583: the project brain keeps the sub-notes a rewritten index note still links. Until now koi deleted them when an agent updated only the index, which left broken links and lost notes.


## v0.14.23 (2026-12-30)
- The pond's koi come in 13 colours instead of 3, patches vary from fish to fish, and about 1 agent in 40 is a golden koi with small sparks ([docs](docs/dashboard.md#pond)) (T-593).

## v0.14.22 (2026-12-30)
- The brain's list of undescribed files gets shorter by itself: brain upkeep takes a `(new file, describe me)` row out once a map note names the file or the file is deleted, so the list no longer grows until it must be split (T-579).

- Fixed: koi reads a weekly reset with a year in it ("Jan 5, 2027, 7pm"). At the turn of the year it showed "reset time unknown" and did not pace the week.
- Removed 8 `limits` settings. koi now always uses 2 attempts, 3 bounces, 3 conflict retries, 1 re-plan and 3 resolver runs per ticket, always runs the conflict resolver, and always learns turn caps (at most 3x the role's turns). Old config files still load and are cleaned once. A ticket whose resolver runs are spent is retried with `koi retry T-x --to in_progress`.

## v0.14.21 (2026-12-30)
- Fewer settings to think about: `tick_seconds`, `limits.tick_seconds`, `limits.warn_quiet_min`, `limits.warn_no_change_min`, `limits.max_background`, `limits.max_merging` and `limits.remote_sync_minutes` are gone; koi always uses what was the default. Old config files keep loading: koi takes the keys out once, keeps your comments and a copy of the file, and names every value that was different ([docs](docs/settings.md#settings-koi-no-longer-has)) (T-621).
- How koi works on a project answers the same verbs: `koi set config KEY VALUE` (`--default`: back to the default), `koi set workflow design|--from FILE`, `koi set workflow --stage ID tool=NAME mcp=A,B`, `koi set role NAME --from FILE|--default|skills=A,B`, `koi create|set|delete rule`, `koi delete role`, and `koi edit config|workflow|role|rule` in your editor. They replace `koi config`, `workflow`, `role`, `rule`, `mcp assign` and `skill assign`, which are gone. Options may stand anywhere: `koi set T-3 -p shop priority=1` ([docs](docs/cli.md#verbs-and-things)) (T-610).
- Projects, skills, MCP servers, releases and paired phones answer the same verbs: `koi create project NAME --idea "..."` or `--repo PATH`, `koi create|delete skill`, `koi create|set|edit|delete mcp` (`enabled=true|false`, `--import`), `koi run mcp` (the health check), `koi create release` and `koi create|delete device`, with `--dry-run` for `delete`. New: `koi edit mcp NAME` opens a definition with its secrets hidden. They replace `koi project`, `skill`, `mcp`, `release`, `dash pair` and `dash revoke`, which are gone ([docs](docs/cli.md#verbs-and-things)) (T-611).
- What koi runs and how it is installed answers the same verbs: `koi run job NAME`, `koi run image|brain|ci-check`, `koi get|set tool`, `koi get|create|delete service` and `koi uninstall`. They replace `koi job` and `koi system`, which are gone; a project whose verify command is the CI check of an older koi keeps merging, with both runners. `install.sh` says clearly when the release it installed is older than itself (T-612).
- `koi -h` fits on one screen, `koi VERB THING -h` prints each example on its own line, and [docs/cli.md](docs/cli.md) is one short page with the table of things and verbs; [docs/tickets.md](docs/tickets.md) explains how to look at, close and drop a ticket and what waits for you. kAI's instructions are shorter and always name the commands this koi has. (T-613)
- Tickets and what waits for you answer the same verbs: `koi set T-3 priority=1 status=done` (all pairs are checked first), `koi create ticket "..."` (= `koi idea`), `koi delete T-3 [--dry-run]` and back with `koi set T-3 status=backlog`; `koi approve T-3` says yes to a gate, an action, data or a house rule, `koi answer T-3 "..."` answers an agent or sends work back, `koi delete todo T-3 A1` takes a row off the list. They replace `edit`, `drop`, `undrop` and `todo`, which are gone ([docs](docs/cli.md#commands)) (T-609).

## v0.14.20 (2026-12-29)
- Everything you set up answers `koi get` and `koi describe`: projects, config, workflow, roles, rules, skills, mcp and devices, with `-o json|yaml|id` for scripts; secrets only say whether they are set. New: `koi describe config KEY`, `koi describe skill NAME`, `koi describe project`. The reading words of the groups (`ls`, `show`, `get`, `path`, `diff`, `status`, `usage`, `devices`) and `koi show` are gone ([docs](docs/cli.md#verbs-and-things)) (T-608).
- Proof shows the pictures that matter: when a run leaves more than 12 files, koi keeps the ones the agent named first (`show_first` in `result.json`) and a fair mix of the rest (phone and desktop, day and night) instead of the first 12 names, keeps the same picture once, and says "12 of 72 pictures" in the ticket view, `koi describe todo` and `koi describe T-3` (T-620).
- T-543: internal cleanup without a change in behaviour: every name is imported from the module that defines it (about 330 pass-through imports are gone, and a test keeps new ones out), and copies, unused code and ticket numbers in comments are removed.

## v0.14.19 (2026-12-29)
- T-567: no sideways scroll on 360px phones, and the Pond no longer says "koi is stopped" while the page is still loading.

- Dashboard on phones and tablets: links, buttons, fields and the kAI width handle that were too small for a finger are now at least 44 px; unused style values are gone (T-567).

- Everything koi reports answers `koi get` and `koi describe`: `koi get todo|usage|cost|models|digest|release|jobs` and `koi describe todo|usage|cost|release|job`, with `-o json|yaml` for scripts; `koi run digest` starts the next digest from now. They replace `usage`, `cost`, `models`, `digest`, `why`, `show release`, `job ls|show` and `todo` as a list with `todo ls|show`, which are gone ([docs](docs/cli.md#verbs-and-things)) (T-607).

## v0.14.18 (2026-12-29)

- Pond: the label of a koi flows along under its fish instead of jumping; it swims in and out with its fish and holds still under the pointer or the keyboard focus (T-616).

- Pond: a finished koi swims straight out also after the pond changed size, instead of circling near the edge; agents that ended while you were not looking at the pond are simply gone (T-617).
- Dashboard: the ticket view, run view, picture viewer, speed panel, Phone dialog, ⋯ sheet, toast, kAI panel and pairing page have the new look, the ticket view shows stage steps under its title, and nothing outside the Pond animates.
- `koi` reads like `kubectl` now: `koi get tickets`, `koi get T-3` (the short card), `koi get runs` and `koi describe T-3` (why it waits, then everything about it), with `-o json|yaml|id` for scripts. They replace `ls`, `show T-3`, `show T-3 --full`, `why T-3` and `logs --list`, which are gone; `koi show release|summary` and `koi why usage|release` stay for now ([docs](docs/cli.md#verbs-and-things)) (T-606)

## v0.14.17 (2026-12-29)

- Fixed: merge tests could fail by chance, depending on their order, because drawing the status loaded the command line in a circle.

## v0.14.16 (2026-12-29)

- Pond: a koi that swims in keeps its shape; it was pressed to one point at the edge of its water until its tail had arrived (T-615).

## v0.14.15 (2026-12-29)

- T-605: koi has no Telegram support any more (no bot commands, no messages to the phone; use the dashboard, terminal or kAI). An old `telegram:` section is ignored and `koi doctor` names the file; delete it, and the bot token line in your `.env` files.
- Dashboard: Board, Dependencies and Queue have the new, quieter look: serif column titles, space instead of boxes, flat cards and tinted tags that meet contrast day and night, and nothing on them moves. All data stays ([docs](docs/dashboard.md#board)) (T-565).

## v0.14.14 (2026-12-28)
- After your OK at an approval gate, koi asks again only when something you can see may have changed: if an agent later changed only tests or docs, or only merged the work branch, the OK stays and the ticket goes on (`koi why T-3` says so). When koi does ask again, the question says what changed since your last OK ([docs](docs/workflow.md#approval-gates)) (T-578).
- koi now notices when a project's tests on GitHub keep failing: after two failures in a row on the work branch, or one on a release, Needs you shows one item with the failed job and a link, and koi files one bug. It closes the item when the tests pass again. `koi doctor` shows the last result, `koi job show ci_results` the routine. Public repositories need no key; a private one needs `Actions: read` on the project's `GITHUB_TOKEN` ([docs](docs/merging.md#tests-on-github)) (T-591).

## v0.14.13 (2026-12-28)
- Agents can see what happens during a click, a hover or an animation: `koi-shot --strip click:SELECTOR` puts frames before, during and after an action in one picture, each with its measured time, and `--states SELECTOR` shows an element normal, hovered, focused and pressed. Runs of tickets that change a user interface use both for the controls and animations they changed. The agent image is rebuilt once after the update ([docs](docs/getting-started.md#film-strips-and-states)) (T-590).
- Dashboard: pressing a tab no longer shows two grey bars beside it. A pressed button or card now gets a tint inside its own shape, tabs and links only change colour, and the keyboard focus ring is no longer cut off (T-589).
- Dashboard: three places in the top bar. The Pond (opens first) has only the water, a sentence on what happens and the idea box; Summary has Needs you, usage with a stop line and an even-pace line, Now (with Restart and Stop), Next, Done today and Released; Board is as before. `#/home` opens the Pond (T-564). Usage reads the same in the top bar, Summary and the speed panel, whose stop line now sits at your reserve. On the Pond the fish keep clear of the sentence and the idea box, and the sentence stands on the water without a box.

## v0.14.12 (2026-12-28)
- kAI: opening kAI now also hides a repository's `.env` again when the file was deleted and made again and the disk (ext4) gave the new file the old one's inode number; before, koi could miss that and kAI could read the file ([docs](docs/kai.md)) (T-592).

## v0.14.11 (2026-12-28)
- Pacing (`billing.pace`) now aims at your stop line (`billing.reserve_for_me`) instead of 100%, for the session and the week, so koi no longer uses up its share early and then waits a day or more for the reset. The points it may run ahead (`pace_week_full`, `pace_week_slow`, the session's 10 and 30) get smaller towards the reset: never more than half of what is left between the even pace and the line. The mark in the usage bars, the pace, the reasons, the resume time and the digest's forecast (`70% line hits first`) all use the same even pace; `koi usage` shows it as `TARGET` instead of `PASSED` ([docs](docs/workflow.md#pacing-the-usage-windows)) (T-588).

## v0.14.10 (2026-12-28)
- The older command names `goal`, `new`, `queue`, `done`, `move`, `actions`, `jobs`, `skills`, `service`, `image`, `brain`, `ci-check` and `uninstall` are gone; koi now treats them like any unknown command. Use `koi idea` (`--ready`), `koi ls --queue`, `koi edit T-3 --status S`, `koi todo`, `koi job`, `koi skill` and `koi system service|image|brain|ci-check|uninstall`. Before you update, look at your scripts and at `koi config get commands.verify`: `koi ci-check` there must become `koi system ci-check`. Telegram's `/goal` and `/done` stay ([docs](docs/cli.md)) (T-585).
- Internal: koi's own brain note `Map - Index - Other modules` is now an index with six notes by topic. No change in behaviour (T-539).
- koi no longer reads setting names of older versions. `git.verify_command` (now `commands.verify`), `git.base_branch` (now `git.release_branch`), `billing.pace_margin_week` (now `billing.pace_week_full` and `billing.pace_week_slow`) and a `max_parallel` at the top of `koi.yaml` (now `defaults.billing.max_parallel`) are errors that name the unknown key, and so is any unknown key under `commands:`. The dashboard's idea request no longer reads `urgent`; it sends `priority`. Files with the current names work as before. A self-update now also checks `koi.yaml` and keeps the old version running when the new one cannot load it ([docs](docs/settings.md)) (T-586).

## v0.14.9 (2026-12-28)
- koi no longer copies its board to GitHub, GitLab or Gitea issues: the command `koi system issues` (and `koi issues`), the settings `issues.*` and the secrets `GITEA_TOKEN` and `GITLAB_TOKEN` are gone. It was off by default; pull requests and releases work as before (T-570).
- koi no longer moves a `~/.koi` in the flat layout of before 9 December 2026 (`~/.koi/config.yaml`, `~/.koi/<project>/koi.yaml`) to today's layout, and `koi down` no longer looks for its pid file. `koi doctor` lists such files as unknown items. Homes in today's layout are not affected ([docs](docs/storage.md)) (T-584).
- With the default `models.quality_bias: quality`, about one in ten first builds of a normal medium ticket now tries the medium model (`models.learning.explore_rate`), until koi has `models.learning.min_samples` judged builds of it; if such a build is sent back or fails, the strongest model takes over. koi never switches the default by itself; `koi models` compares both ([docs](docs/workflow.md#trying-the-medium-model-on-lifted-builds)) (T-581).
- `models.quality_bias: cost` and `balanced` now do for builds what the docs say: installs on `cost` build medium and large tickets on the medium tier, installs on `balanced` medium ones (before, both used the strongest tier). To keep the strongest: `koi config set models.routing.builder.medium large` (T-581).
- `koi models` compares medium builds that started on the medium model with those on the strongest one by the cost of the whole ticket: repeat runs, reviews, reverts and later bugs. With enough merged tickets on both sides it says which costs less and, if that is the medium model, the command to use it; koi never switches by itself. `-a` shows the table, `--json` has it as `builds` ([docs](docs/cli.md)) (T-582).
- When a review finds only small things (docs, changelog, a house rule, a missing test), the fix runs once on the medium model instead of the strongest one; if that is not enough, the strongest takes over. `koi why T-3` shows it as `small fix: …`. The builder and uiux also check the house rules against their own diff before they finish ([docs](docs/workflow.md)) (T-580).

## v0.14.8 (2026-12-28)
- The settings `lane.solo` and `lane.solo_review` are gone: they promised that small tickets skip the review, which never happened in the workflows koi ships, so nothing changes there. An old `lane:` section is ignored; in a stage list of your own whose review has only the role `reviewer`, small tickets are now reviewed too (T-558).
- Removed code that nothing in koi reached any more: old plain-text versions of reports, git helpers of the former batch merge, leftovers of the dashboard's MCP test button and unused colours. No command, setting or page changes. `DESIGN.md`, `README.md` and the docs describe the roles koi really has: builder, uiux, reviewer, resolver and architect (T-559).

## v0.14.7 (2026-12-27)
- koi no longer files a `koi-autogenerated: Split the brain note …` ticket: it splits a brain note itself, without AI, once the note is over `brain.max_note_lines` ([docs](docs/settings.md)) (T-538).
- The dashboard's Pond page shows water seen from above with one koi per running agent; a fish's label opens its ticket or run. It stands still with reduced motion and stops drawing when unseen (T-563).

## v0.14.6 (2026-12-27)
- koi no longer files "Split the brain note …" ideas: brain upkeep splits a long note itself, without AI, and now does so in the same pass that made the note too long ([docs](docs/settings.md)).
- `koi skill ls` also shows koi's built-in design guide (`frontend-design`): that every UI ticket gets it, that it is off, or that your own skill replaces it; `rm` and `assign` say how to switch it off or replace it. `koi doctor` warns about a skill that none of at least 10 recent runs opened, and kAI suggests up to three skills that fit your project when you ask, or at setup if one clearly fits ([docs](docs/kai.md#skills)) (T-577).
- Agents get the variables of the project's test command: with `commands.verify: PYTHONPATH=src python3 -m pytest -q` every command an agent starts has `PYTHONPATH`, also in a subfolder, so it no longer fails on "module not found". Nothing to configure; values with shell syntax, secrets and koi's own variables are left out ([docs](docs/executors.md#variables-of-the-test-command)) (T-572).
- Skills are easier to add and to judge: `koi skill add` also takes the address of a folder on GitHub (it shows the text, licence, files and scripts, asks, and keeps the commit; it runs nothing of it), and `koi skill ls` shows which roles really get each skill, how many runs got it in the last 30 days and how many opened it. kAI does all of it when you ask. In `koi skill ls --json`, `roles` now lists only roles whose runs get the skill (T-534).
- The built-in `programmer` role is gone: the builder does its work, and `role: programmer` on a ticket means the builder. A stage that writes code uses `builder` or `uiux`; for your own prompt use `koi role set builder` ([your own stages and roles](docs/workflow.md#your-own-stages-and-roles)). `koi cost` counts conflicts it solved under `builder`, old ones too. Before you update, open your config files with `koi config edit` and delete `models.effort.programmer` (koi does not load a config that has it), `models.routing.programmer` and `programmer:` under `roles:` and `skills.roles`, and use `builder` in a stage list of your own (T-556).
- The built-in `planner` role is gone; the builder plans, splits, re-plans and closes "not a bug" as before, and `limits.plan_ahead` (with its wait reason) went with it. For a planning step write [your own role](docs/workflow.md#your-own-stages-and-roles) (it may be called `planner`); koi then plans every idea, one at a time unless you raise that role's `max_parallel`. Before you update, open your config files with `koi config edit` and delete `limits.plan_ahead`, `models.effort.planner`, `models.routing.planner` and a `planner:` entry under `roles:` you no longer use: koi does not load a config with an unknown `limits` or `models.effort` key (T-555).
- The reviewer, planner and architect get fewer refused commands: `timeout N` before the test command, `git -C` for the run's own repository and edits in the run's `out/` folder are allowed now, and their Write tool works only in that folder. The live view and `koi logs` say `Not allowed for the reviewer; it goes on another way` instead of "requires approval", because a run never waits for one; refused calls no longer count as failed steps in the "may be stuck" warning ([docs](docs/roles.md#commands-of-limited-roles)) (T-569).
- Dashboard: the board column "Your OK" (every stage of kind `approve`, whatever its name) hides while no ticket waits there, like "Needs you", "Paused" and "Split"; the board stays on the column you look at when one appears or goes ([docs](docs/dashboard.md#board)) (T-576).


## v0.14.5 (2026-12-27)
- "Your OK" with `when: design` (preset `design`) asks only about design work: tickets with the role `uiux`, and tickets whose agent marked them as a design change (`"design": true` in result.json). A screenshot in the proof is no longer a reason to ask, and `proof.mode` no longer matters for it; `koi why T-3` says why a ticket was not asked about ([docs](docs/workflow.md#approval-gates)) (T-575).
- Removed the planner questions with ids and defaults (`Q1`): `koi todo answer T-3 Q1`, `--defaults`, their card in Needs you, their line in `koi cost --overhead`, the `default` and `question` values of `koi todo --json`, and the setting `planner.questions`. An agent that needs your decision holds its ticket as before; answer it in Needs you or with `koi retry T-3 --note "…"` ([docs](docs/workflow.md#when-an-agent-asks-you)) (T-554).
- The dashboard and the pairing page have a new look: Newsreader headings and Schibsted Grotesk text (served by koi itself), water colours by day and night, fewer boxes, and koi red only where it means something.
- The built-in `tester` role and the full check that only it started are gone; the merge still runs `commands.verify` on the merged code, now also when somebody pushed meanwhile. For a test step write [your own role](docs/workflow.md#your-own-stages-and-roles) (it may be called `tester`). Before you update, open your config files with `koi config edit` and delete `limits.max_checks`, `git.check_command`, `git.check_timeout_min` and `models.effort.tester`: koi does not load a config that has one of them. A left-over `commands.check` does nothing.

## v0.14.4 (2026-12-27)
- koi removes the branches finished tickets leave behind (daily job `home_cleanup`, no AI): a `koi/T-…` branch of a done, dropped or split ticket whose commits are all in the work or release branch, on the remote only when koi pushed it, and worktree entries of koi whose folder is gone. The event `branch_cleanup` keeps the commits, and `koi doctor` lists finished tickets with commits that were never merged (T-541).

## v0.14.3 (2026-12-27)
- kAI knows the step "Your OK" for design changes: when it sets up a project with a UI it asks "Do you want to see design changes before they merge?" (default no), and it turns the step on or off later when you say so ([docs](docs/kai.md#setup-mode-koi-init)) (T-568).
- Agents that build a ticket which changes a user interface now get a design guide in their prompt (Anthropic's `frontend-design`, Apache-2.0, about 2,300 tokens per run), whatever the workflow or AI tool. koi recognises such tickets by role, files or clear words. Your own skill named `frontend-design` replaces the guide; `skills.design_guide: false` switches it off (T-560).
- Fixed: a ticket in Ready that the builder takes now waits for the agent tool set on the `planned` stage. Before, koi checked the usage limits and picked the model for the tool of the Ideas stage, so with `tool: codex` on `planned` the ticket waited for Claude's usage. koi's own tests now run on the `default` workflow (T-552).
- Change the workflow by talking to kAI: "add a tester after the review" or "go back to the default". It shows the steps before and after and saves only after your yes ([docs](docs/kai.md#change-the-workflow)). New: `koi workflow set|preset --dry-run`; a saved change prints the steps before and after too (T-551).
- T-561: a test now fails when the dashboard loses a tag, a usage line or an action (`tests/test_dashboard_parity.py`; an inventory entry leaves only when the owner says so).
- The workflow koi ships is now called `default` (before: `lean`), in settings, commands and docs, and has no `testing` stage. Before you update, open each project file with `koi config edit`: delete the line `workflow: lean`, and in a stage list copied from `lean` delete the `testing` stage; neither loads any more. Move tickets that are still in `testing` to another stage too (`koi edit T-3 --status in_progress`). `koi workflow show` calls a stage list `custom`, and `koi cost --overhead` calls old tickets without a label `unlabelled` (T-549).

- T-557: koi no longer ships a skill: `ui-ux-pro-max` and the notion of bundled skills are removed, the `uiux` role gets no skill by default, and `koi skill ls` has no source column. Your own skills (`koi skill add`, `assign`) work as before; a config that still names `ui-ux-pro-max` under `skills:` does not load.
- The workflow presets are now only `default` and `design`: `standard`, `solo`, `strict` and `docs-only` are gone, and so is the `security` role; a config that names one does not load. For other steps, write [your own stages and roles](docs/workflow.md#your-own-stages-and-roles). Fixed: a role of your own without `tools` in the config could not start with Claude Code (T-550).

## v0.14.2 (2026-12-26)
- Fixed: after an update koi reported a new daily job as `never ran` at once and filed a ticket for it (`koi health: routines: home_cleanup (never ran)`). The time now counts per routine, from when koi first saw it switched on; a routine you turn on later gets its full interval too (T-536).

## v0.14.1 (2026-12-26)
- While koi waits for tokens it refreshes the agent image (job `image_refresh`, no AI): it rebuilds the image when the base image has an update, with the same tool versions, and builds a due tool update ahead. The agent runs of a project now share pip's and npm's downloads, so they no longer fetch the same packages every time (`runner.package_cache_gb`, default 5, 0 = off) (T-154).

## v0.14.0 (2026-12-26)
- New daily jobs that cost no AI tokens (T-153). `home_cleanup` runs while no agent works, for example while koi is paused: it removes stopped koi containers and old untagged koi images, shrinks koi's databases, rotates `koi.log` and, with the new setting `home_max_gb`, keeps `~/.koi` under a size by deleting the oldest run folders of closed tickets. `backup` saves settings, boards and brains to `~/.koi/state/backups` and keeps the newest 7 (`backup_keep`, `0` = off); your tokens are only in it with `backup_secrets`.

## v0.13.15 (2026-12-26)
- Automatic releases no longer wait for the next usage window: when every open ticket only waits for usage or budget (not for you, another ticket or a merge), koi counts as idle and releases the merged work at once (T-151).
- The dashboard has a **Pond** page: every running agent of all projects side by side, each a little koi with its role, ticket, phase, time, cost, progress and warnings; a click opens its live feed (T-526).
- koi warns when a running agent may be stuck: the same command again and again, many failed steps, refused tool calls, no output for 10 minutes or no file change for 20 (`limits.warn_quiet_min`, `limits.warn_no_change_min`, 0 = off). **Watch live** shows it as a badge, `koi status` as a word after the ticket, and you get one message per run and kind. koi never stops the agent for it (T-523).
- **Watch live** on the dashboard shows what a run did so far: test results over time (`failing 3 -> 1 -> 0`), turns used of its limit, context size, and the changed files with a small diff preview (T-522).
- The dashboard's view of a running agent has **Stop** (pauses the ticket) and **Restart** (the same stage starts again, no attempt counted). Both ask first and keep the work so far. An agent that finishes while a person stops it now keeps its result (T-525).
- The run view of the dashboard (**Watch live**) shows the CPU and memory a running agent's Docker container uses, e.g. `CPU 103% · 1.2 of 4 GiB` (T-524).

## v0.13.14 (2026-12-26)

- koi no longer stands still while it tests a release (often 4 to 9 minutes): the tests run in the background, so kAI opens, agents start and stop, and requests from the dashboard and Telegram are answered at once. Only merges wait, so that what was tested is what is released. While koi is busy with another step, the kAI panel says with what.

## v0.13.13 (2026-12-26)
- `koi show T-x --full` and the Runs section of the dashboard's ticket view show where a ticket's time went: every run (with `try 2` for a repeated role), merge and wait in order with its duration, and how long koi worked and waited in total (T-520).
- Fixed: pausing a ticket and resuming it at once, while its builder still runs, put it in Ideas on the board although the builder went on. It now returns to Building (T-527).
- Fixed: koi no longer files a ticket to split a full `Decisions YYYY-MM` archive of the project brain, or warns about it after a merge. koi fills these pages up to the line limit itself, so such a ticket could never be resolved (T-447).
- Quieter event log: a pacing or budget message that only changes its numbers is written again after an hour, not every minute or two, and ideas koi skips (a cap is reached) are one line per pass (`35 ideas skipped: open cap reached`), written only when something changed or an hour passed. `koi digest` shows the count (T-359).
- Fixed: koi no longer files a "Split the brain note" ticket, or warns after a merge, about the monthly archives of the brain's decisions (`Decisions 2026-12 part 3`): koi fills those pages up to the line limit itself, so there is nothing to split (T-448).
- Fixed: koi no longer files the idea "Split the brain note Decisions YYYY-MM", nor warns after a merge that such an archive is near its line limit: koi fills the monthly archives of `Log` and `Decisions` up to the limit by itself, so there is nothing to split (T-449).

## v0.13.12 (2026-12-25)
- After a pause for the pace of the session or the week, koi goes on only when usage is 2 points under the limit where it paused (new setting `billing.pace_resume_margin`), so it works longer at a time. The resume time follows the same rule, a pause whose time is up but still has no room goes on quietly instead of resuming and pausing again at once, and the pause says where it goes on (T-326).

## v0.13.11 (2026-12-25)
- Fixed: a session window that has not started yet (`0% used`, no reset time, as right after a session reset) no longer slows koi to 1 agent; up to 10% used without a reset time there is no session pacing, above it koi still plays safe. koi also reads `/usage` again 10 seconds after a window ends (T-301).

## v0.13.10 (2026-12-25)
- Fixed: when a run used all its turns and left no handoff, koi copied the end of its transcript to the ticket and the next agent as it was. Secrets in it are now replaced by `***`: koi's own, those of MCP servers, values such as `..._TOKEN=` or `..._PASSWORD=` in an env dump, and passwords in URLs (T-284).

## v0.13.9 (2026-12-25)
- The board's Split column shows each split idea as a group: a progress bar, its parts as chips with their stage (click to open), a warning when a part needs you, closest to finished first; the header counts the groups, and parts in other columns say `part of T-145` in the group's colour. `koi status` has a `SPLIT` line per idea with `n of m done` (T-198).

## v0.13.8 (2026-12-25)
- Ticket ids are plain numbers without leading zeros: `T-1`, `T-23`, `T-14233`. Tickets that already have an id like `T-007` keep it, and `7`, `T-7` and `T-007` all find them, in commands and in ticket headers (T-127).

## v0.13.7 (2026-12-25)

- Fixed: on the dashboard's Board tab a sideways touchpad swipe (or shift+wheel) now scrolls the board with the pointer over a column too, not only in the gaps between columns (T-125).

## v0.13.6 (2026-12-25)
- Fix: projects of equal priority now share free agent slots in turn (as Hatchet's groups do): the project whose last start is longest ago goes first, so with one slot two projects take turns instead of the first one always winning. Bugs and priority still go first (T-519).


## v0.13.5 (2026-12-25)

- Fixed: when koi was killed while it published a release or a hotfix, the unpublished tag could be deployed and the finished work waited for the next merge. koi now checks at the next start whether the release got out: it finishes the bookkeeping once, or removes its tag and releases the same version again. With an unreachable remote it changes nothing and waits (T-518).

## v0.13.4 (2026-12-25)
- Fix: when koi is killed (crash, reboot, `kill -9`) while it starts a run, the stage starts again after the restart instead of asking you about a `TypeError`; an agent container whose name was not saved yet is removed first. When koi is killed while it processes a finished run, it goes on with that result instead of paying for the stage again, and nothing is recorded twice (T-517).

## v0.13.3 (2026-12-25)

- Fixed: a deploy, health check or fetch of remote data that had just started could be reported as interrupted while its command was still running, and the next one could start next to it. koi now reads the state of the command once per look (T-521).

## v0.13.2 (2026-12-25)
- A run that ends because the AI service is overloaded or cannot be reached no longer counts as a failed attempt. koi keeps the ticket and its model, waits 1 to 15 minutes before the next run of that tool, and tells you once; other tools and command stages go on. `koi ls --queue` and `koi why T-x` say until when, `koi resume --force` tries at once (T-516).
- Telegram `/cost` now uses the same data as `koi cost` in a short phone layout (total, roles, top 5 tickets, merges); the old cost text builders left `ops.py`.

## v0.13.1 (2026-12-25)

- Internal: a test keeps every file of koi within the default size limits, and `docs/architecture.md` and `CLAUDE.md` name the modules of the splits. No change in behaviour (T-515).
- Internal: `ops.py` is split: the ticket and decision texts are in `ops_status.py`, the brain steps when a ticket ends in `ops_brain.py`, the cost texts in `ops_cost.py`; `ops` re-exports every name. No change in behaviour (T-510).
- Internal: `yamledit.py` is split into `envedit.py` (.env text) and `filewrite.py` (atomic writes, backups), and the release rules of `release.py` moved to `release_decide.py`; the old modules re-export every name. No change in behaviour (T-514).
- Internal: `supervisor.py` is split into `supervisor_parts/` (`scheduling.py`, `state_file.py`, `restart.py`); `supervisor` stays the module callers import. No change in behaviour (T-509).
- Telegram's `/status`, `/usage`, `/digest` and `koi digest` answer in short lines, the fact first, then the number. `/status` shows state, agents, usage, what runs, how many wait for what and what needs you with its command; ticket lists, decisions, events and the full texts stay in `/show`, `/why` and `koi why` (T-492).

## v0.13.0 (2026-12-25)

- T-512: `doctor.py` is split into `runner_doctor.py`, `project_doctor.py` and `skills_doctor.py`; no behaviour change.
- New agent tool `gemini`: Google's Gemini CLI runs a project, a stage (`koi workflow edit --stage ID --tool gemini`) or the fallback, logged in with `GEMINI_API_KEY` or your Google login. `koi system image build --tools claude,gemini` adds it to the image; `koi doctor`, `koi logs` and the dashboard know it. On a machine with only `gemini`, new projects now use it. Tokens are recorded, cost is 0; MCP stages are refused. Not yet tried with a real account (T-506).
- `koi status`, `koi ls` and `koi show` stay within the terminal width when a title has wide characters (CJK, emoji). A new test guards the short output of `docs/glance.md`, and the designer agent's prompt asks for short statuses (T-494).
- Internal: `config.py` is split into `config_sections.py`, `config_builders.py`, `config_secrets.py` and `config_template.py`; `config` stays the module callers import. No change in behaviour (T-508).
- New agent tool `copilot`: the GitHub Copilot CLI runs a project, a stage (`koi workflow edit --stage ID --tool copilot`) or the fallback, with `COPILOT_GITHUB_TOKEN` as its only login. `koi system image build --tools claude,copilot` adds it to the image; `koi doctor`, `koi logs` and the dashboard know it. Runs use your plan's premium requests and are recorded at cost 0; MCP stages are refused. Not yet tried with a real account (T-505).

- Internal: `brain.py` and `brainsplit.py` are split: the rules of a note are in `brain_rules.py`, the append-only notes in `brain_log.py`, reading a note for a split in `brainparse.py`; `brain` and `brainsplit` stay the modules callers import. No change in behaviour (T-513).

- Telegram messages koi sends by itself are one short line, for example `✓ T-049 merged · $1.20` or `‖ paused · session 90% · until 22:40`, with what to do on a second line. Questions stay whole, and `koi logs --events` keeps every full sentence (T-493).
- `koi ls --queue`, `koi doctor` and `koi job ls` show short words: one row per wait reason with every ticket id, doctor problems first with each fix whole on its own line (`koi doctor -a` lists passed checks), and jobs as name, state, last and next run (details in `koi job show NAME`) (T-490).
## v0.12.12 (2026-12-24)

- `koi config ls` and `koi models` show only what matters: changed or detected settings, and the picks in short; `-a` shows everything (T-489).
- Run folders no longer grow forever: the new daily job `run_cleanup` (`koi job ls`) deletes the prompt folder of runs of closed tickets after 3 days, compresses their transcripts after 7 days (`koi logs` and the dashboard read them as before) and deletes the folder of every ended run after `runs.keep_days` days. The default is 90, and the first cleanup runs right after the update: set `koi config set runs.keep_days 0` before it to keep old folders. Costs and statistics stay. `koi doctor` shows the size of the runs folder (T-400).
- Internal: `gitops.py` is split into `gitcore.py`, `gitworkspace.py`, `gitremote.py` and `gitmerge.py`; `gitops` stays the one module callers import. No change in behaviour (T-511).
- Internal: `settings.py` is split into `settings_schema.py`, `settings_sections.py`, `settings_registry.py`, `settings_values.py` and `settings_text.py`; `settings` stays the one module callers import. No change in behaviour (T-507).

## v0.12.11 (2026-12-24)

- Phone: a paired phone whose browser dropped the login signs in again with a 6-digit code from the computer (the Phone button, `koi status`) or Telegram, no new pairing. A link from another site no longer ends on the pairing page, the page says which browsers forget the login, koi can be added to the Home Screen, and Docker addresses are no longer offered (T-296).
- `koi logs` and the dashboard's run view show what an agent thought before it acted, as short `Thinking: ...` lines. `koi logs RUN --full` and **details** in the dashboard show the whole thought. koi now asks Claude for its thinking summaries, so this works for runs started from this version on (T-394).

## v0.12.10 (2026-12-24)

- Dashboard: the board's Done column shows every closed ticket, the last closed first, and loads more as you scroll or use the keyboard. Dropped tickets are in it too, with the tag `dropped` and the reason; the Dropped column, **Show dropped tickets** and "Show latest 12" are gone (T-180).

- Dashboard on a phone: the top bar is one slim row that gets slimmer as you scroll, with the project, a status mark and your session and week usage. Pause, Stop all, Phone, kAI, the theme and the usage bars with short reset times (`resets 20:00`, `resets Tue`) are behind **⋯**. Board cards show their tags side by side. The Phone dialog shows the LAN address phones can open instead of the address inside Docker (T-295).

## v0.12.9 (2026-12-24)

- Work without AI has one plain label on board cards, in the ticket view, the Queue tab, `koi status`, `koi ls` and `koi show`: `full tests · no AI · 4 min`, `merge tests`, `resolving conflicts (rules)`, `refreshing branch`, `command stage: lint`. A card that waits says for what: `waiting · paced`, `waiting for a free slot` (T-272).
## v0.12.8 (2026-12-24)

- The model reason of a run says what escalated it: `escalated: sonnet → opus after 2 rejections (last: reviewer haiku, run 727)`. One rejection, a rebase or a continued run no longer moves a learned or explored cheaper model up to the default one: `models.escalate_after` counts for it too. `koi cost` and `koi models` count opus runs by cause, and `koi models` shows the reason of the newest escalated run per role (T-205).

## v0.12.7 (2026-12-24)
- Drop a ticket you will not do: `koi drop T-x --reason "…"` or **Drop this ticket** in the ticket view. Its agent stops, it leaves the board and counts nowhere as done; its log and runs stay, its branch becomes the git tag `dropped/T-x`, and `koi undrop T-x` puts it back in Ideas. A split ticket can take its open parts along. Tickets that depend on a dropped one show in Needs you; `koi edit T-y --without T-x` lets them go on (T-201).

## v0.12.6 (2026-12-24)

- Dashboard: a new person can send an idea, answer, approve and see the result with the keyboard alone, without AI. Fixed on the way: a kAI panel that cannot open closes itself, questions are no longer called "Stuck", the keyboard stays in Needs you after an answer, hints are readable in the dark look, "Show latest 12" stays at the top of the Done column, and times and stage names have one format. The page script is 28% smaller than in v0.10.50 (122,600 of 170,604 bytes) and docs/dashboard.md is short (T-484).

- Watch live: the dashboard and `koi logs` show a run as plain sentences: the agent's own words first, its steps below (`Ran the tests: 812 passed, 2 failed`), errors with one line why, and a header with the phase, time, cost and model. **Raw** and `koi logs --raw` show the old output (T-199).
- Dashboard: ticket text, handoffs, `.md` proof files and questions show markdown formatted (headings, lists, checkboxes, tables, code, links) instead of raw text (T-189).

## v0.12.5 (2026-12-24)

- Needs you says for each item what it blocks: other tickets, a split parent, the next release, only its own ticket or nothing. What blocks most comes first, with one line on what to do, in the dashboard, `koi todo`, `koi status` and Telegram. The BLOCKING column of `koi todo` is now BLOCKS (T-188).
- Dashboard: the server answers only what Home, the Board, the ticket view, kAI and the Phone dialog use. The endpoints for settings, workflow, roles, skills, MCP, models, overhead, history, jobs, sweeps, decisions, release and repo detection are gone (404): use the `koi` commands. Adding an existing repository through `POST /api/projects` answers 400 and names `koi project add PATH`. The phone switch has its own `POST /api/lan`, on the computer koi runs on only. koi no longer writes `history.json` for the dashboard (T-483).
- Dashboard: the Speed panel, pause line, health alerts and Queue show bars and short words; sentences and settings sit behind a closed "why" (T-491).
- `koi show T-x` is now a short card: stage, why it waits, cost and the next step. `koi show T-x --full` (or `-n N`) prints everything as before. `koi why T-x` starts with the full reason and the setting that changes it, and `koi why usage` explains how many agents koi runs (T-488).
- Dashboard: only Home, the Board, the ticket view, kAI and the Phone dialog remain. The old pages (Runs, History, Release, Models, Settings, Workflow, MCP, Maintenance, Project summary) are gone; each action has a `koi` command (table in docs/dashboard.md), old bookmarks open Home or the Board, and the speed panel shows the command for each setting with a Copy button (T-482).
- `koi status`, `koi ls` and `koi usage` have a new look you can read in a few seconds: usage as bars, one short word on why a ticket waits, the reason koi is slowed only once, and every problem with its command. The new `koi logs --events` shows every event with its whole text; `koi status` keeps only those that matter to you. `koi ls --json` and `-q` are unchanged (T-487).
- Tables in the terminal always fit its width: long text in any column wraps or is cut, ids and numbers stay whole. `--json` output has short words for why something waits (`short`, `word`) and an `ok`, `slow` or `stop` state per usage window; all old fields are unchanged (T-486).

## v0.12.4 (2026-12-24)

- Dashboard: "What do you want to build?" creates the project, files the idea and opens kAI in setup mode for it. Without Docker or a Claude login the project is still created and the page says what happened; a taken name keeps your text (T-479).
- Dashboard: the Board, Dependencies and Queue tabs have the new, cleaner look; a board card leads with the title and one line on why it waits; the dependency graph and queue use the whole width and wrap long text.
- Dashboard: the ticket view shows one sentence on where a ticket is and why it waits, what it needs from you, the proof and the actions; everything else is behind **Details**. Focus now moves into the view when it opens.

- Weekly architecture review: once a week one strong-model run (new role `architect`) looks at the whole code for things built twice, rules applied in only one of two places and growing files, and files at most one cleanup ticket; it may also propose house rules. **It uses tokens.** The first one runs a week after this update; `koi job run architecture_review` starts one now, `koi config set architecture_review.enabled false` turns it off (docs/routines.md#weekly-architecture-review) (T-474).

## v0.12.3 (2026-12-24)

- Everything the old dashboard pages do now has a command that needs no editor: `koi workflow set --from FILE` and `koi workflow show --yaml`, `koi role show NAME` and `koi role set NAME --from FILE` (`-` = standard input), `koi logs --list`, `koi show summary`; `koi show release` also lists the tickets that wait for a release. kAI can use them all (T-476).
- Dashboard: Home is now an idea box, "Needs you" (answered in place), Now, Next and Done today with proof pictures, and a "New project" question. The digest, agent, decision, project, test sweep and "What happened" cards and "Add an existing repository" left Home: use `koi digest`, `koi show`, `koi job show`, `koi project ls` and `koi project add`.

- Agents can propose house rules (`house_rules_proposed` in `result.json`) when they see the same mistake in several places. A proposal is a `RULES` row in `koi todo`, `koi status` and the dashboard, with one notification; `koi todo apply RULES NAME` accepts it and `koi todo done RULES NAME` dismisses it for good. Nothing becomes a rule without your yes (docs/roles.md#house-rules) (T-472).
- README quick start and docs/getting-started.md show the first run with Claude, Codex and your own model side by side, and say that only kAI needs Claude. A new end-to-end test plays a newcomer with only codex and one with only claude, from `install.sh` to a done ticket (T-504).
- `koi system tool` (run by `install.sh`) creates `~/.koi/config/secrets.env` when it is missing, so the login step it prints names a file that exists before the first project (T-504).
- Dashboard: *Add an existing repository* and *New project* ask which AI tool the project uses, with the one found on the machine koi runs on chosen, also when the dashboard runs in Docker; local-ai asks for its model and server address (T-503).
- Dashboard: new top bar (project, status sentence, usage, pause/resume, stop, Phone, Board, kAI, theme) instead of the side navigation; Home and Board are the places and use the full width; phone pairing moved to a Phone dialog; Activity, Insights and Settings are under "Old pages" (T-477).
- Internal: a scan without AI that lists often changed files, files growing past the size limit and functions that look built twice (`koi.archscan`), as a starting point for a coming weekly architecture review; nothing runs it yet (T-473).
- `install.sh` asks which AI tool you use (claude, codex or local-ai; the one found on the machine is the default), builds the agent image with it and shows its login step. Without a question: `KOI_TOOLS=codex,claude` or `curl ... | sh -s -- --tool codex`. The new command `koi system tool` shows or changes the choice. Upgrades ask nothing on a machine with a saved choice or projects, and the image keeps its tools (T-502).
- `koi init`, `koi project add` and `koi project new` ask which AI tool the project uses (claude, codex or local-ai; the one found on this machine is the default) and save it. New flags `--tool`, `--local-model` and `--local-url`, and a machine-wide setting `new_project_tool`. A project on another tool is set up without kAI unless a Claude credential is already set. Existing projects keep their tool (T-500).
- House rules per project: `koi rule add NAME "TEXT"` (also `ls`, `edit`, `rm`) keeps a short list of rules every change must follow. Every agent reads them, and the reviewer sends a change that breaks one back with the rule's name in the ticket log (docs/roles.md#house-rules) (T-471).
- `koi doctor` and the NEXT STEPS of `koi init` check and name only the AI tools the project uses: a codex or local-ai project gets no Claude warnings and is told how to log in to, install or start its own tool. A missing CLI or login of the project's own tool now fails the doctor (T-501).

## v0.12.2 (2026-12-24)

- Wording: help, settings help and docs say AI tool / agent / model where the text is not about Claude; a failed login of a run on another tool (codex, local-ai) names that tool (T-433).

## v0.12.1 (2026-12-24)
- One agent per file in new projects: `limits.max_same_file` now starts at 1, so tickets run in parallel only when they touch different files, and `koi ls` says which file a ticket waits for and who has it (`waits: src/a.py (T-003 has it first)`). In every project a ticket in Merging now keeps its files until it has merged (with `git.auto_merge: false`: until you merge it), and tickets linked with `ships_with` never wait for each other. Existing projects keep their limit (3 unless set); opt in with `koi config set limits.max_same_file 1` (T-389).

## v0.12.0 (2026-12-24)

- Approved design of an at-a-glance look (symbols, bars, short words) in docs/glance.md; no output changes yet (T-485).
- Stronger models where code is written and reviewed: builder, programmer and reviewer now run medium and large tickets on the large tier (opus), and learning no longer moves them to a cheaper model. This costs more; `koi models` shows the expected change per week. New setting `models.quality_bias`: `quality` (default), `balanced` (only large tickets) or `cost` (as before). A tier you set in `models.routing` still wins (T-388).
- New setting `data.remote`: how to fetch a copy of data from another machine, for example over ssh (docs/data.md). koi checks and shows it but does not fetch yet. Only you can set it, with `koi config edit`; agents and the dashboard cannot. `koi config ls` and the dashboard now list the `runner.mount*` settings under Data (T-496).
- Data from other machines (`data.remote`): `koi job ls|show|run data-<source>` shows when each source was fetched and fetches it now. A failed fetch sends one message and is a `DATA F-<source>` row in `koi todo`, `koi status` and the dashboard (Fetch again, Dismiss), and `koi doctor` warns about failed or old fetches, copies that are too large, and `ssh` without `BatchMode=yes` (docs/data.md) (T-498).

## v0.11.1 (2026-12-24)
- Every ticket in Needs you now shows in `koi todo` (also `-v` and the new `--json`), `koi status`, `koi digest`, Telegram `/status` and the dashboard's Needs you, with the reason (an agent's question, too many failures, a conflict, a used-up budget) and the command that lets it go on, mostly `koi retry T-3 --note "your answer"`. Before, `koi todo` and `koi status` could say that nothing needs you while a ticket waited. All places use one list, so their counts are the same; the count now also includes questions that go on with their default, and DATA rows (T-499).


## v0.11.0 (2026-12-24)


- Pictures in the kAI panel: click (or tap) the path of an agent's screenshot and it opens over the page, with the other pictures of that run one arrow key away.

- koi fetches the data of `data.remote` on your machine (first right after you add it, then every `every_hours`) and gives each agent run its own copy in `data/<name>`. Agents never get the command or your keys, and never wait for a fetch; a failed fetch keeps the last good copy (docs/data.md) (T-497).

- New setting `data.remote`: how to fetch a copy of data from another machine, for example over ssh (docs/data.md). Only you can set it, with `koi config edit`; agents and the dashboard cannot. `koi config ls` and the dashboard now list the `runner.mount*` settings under Data (T-496).
- Knowledge sources: agents can read notes from outside the repo first, e.g. the brief and decision log of an Obsidian vault (`knowledge.sources`, docs/knowledge.md). Each run gets its own copy of the text notes, so the originals never change; dotfiles, `.env` files, other file types and links are left out. `koi doctor` warns about missing or refused sources, and `koi config set` now writes lists inside a mapping (T-495).

## v0.10.51 (2026-12-23)


- Closing or pausing a ticket (also `koi edit --status needs_human` and the like, from the CLI, the dashboard, Telegram or kAI) now stops its running agent, command, full check or merge tests within a tick or two. The work so far is kept, no failed attempt counts, and the run says why, e.g. `stopped: the ticket was closed` (T-469).

- Releases (manual, automatic and hotfix) work in projects without a CHANGELOG.md: the notes come from the ticket titles and no file is created. With the default `git.release: auto` such a project now releases by itself.

## v0.10.50 (2026-12-23)

- Checks, merges, branch updates, command stages, deploys and idle jobs now show as running: in `koi ls --queue` and the dashboard Queue (counted apart from the agents, e.g. `2 of 2, 1 check, 1 merge`), as a blue `no AI` badge on the board card, and in the notes of `koi status` and `koi ls` (T-441).

## v0.10.49 (2026-12-23)

- Dashboard: Approve or Answer a ticket that waits for your OK next to its screenshots, and Try again or Dismiss a failed deploy (T-466).
- koi keeps the agent tools in the agent image up to date (Claude Code, codex): the weekly job `tool_update` builds an image with the newest versions, checks that every tool starts and every Claude model answers, and only then uses it. Running agents are not touched. A failed update keeps the old image and is a `TOOLS` item in `koi todo`. `koi doctor` shows the versions and whether newer ones exist. This is on by default; `runner.tool_versions: pinned` keeps the versions koi ships, and `runner.tool_check_paid` allows the test prompts where they cost money (docs/executors.md).
- Deploys are jobs: `koi job ls|show|run deploy-<env>` lists and retries them, and a failed deploy is a `DEPLOY` item in `koi todo` and `koi status`.

- Approval gates can be handled from the terminal: `koi todo` lists them, `koi todo show|done|answer T-12 G1` shows, approves or sends back; `koi status`, `ls`, `show`, Telegram `/status`, `koi doctor` and `koi config ls` show them, and `koi done` / `/done` refuse to skip an open gate (T-465).
- T-461: koi runs the deploys in `commands.deploy` on your machine: after a merge, after a release, then the health check. It tells you when one fails and never tries the same commit again by itself. New settings never deploy what is already there. Environments you set before this version are live now, from the next merge or release on (docs/deploy.md).
- T-464: a workflow stage of `kind: approve` holds a ticket until you say OK or answer what to change, with a checklist and `when: all | design`. The new preset `design` is `lean` plus that stop for design work. The commands that answer (`koi todo done` and `koi todo answer`) come with the next ticket (docs/workflow.md#approval-gates).

## v0.10.48 (2026-12-23)
- koi says that it is slowing down also while every agent slot is busy, not "Full speed".
- The usage kept for you (`billing.reserve_for_me`) is now also kept from running agents: at that line koi stops them, saves their work and goes on after the reset. Before, it only started no new ones.

## v0.10.47 (2026-12-23)
- The dashboard's speed panel shows your usage windows also while every agent slot is busy.

## v0.10.46 (2026-12-23)
- `koi doctor` and `koi status` no longer warn about runs of roles your workflow no longer starts (for example `planner` on the lean workflow); such a warning could never clear.

## v0.10.45 (2026-12-23)
- After a Claude usage reset koi goes on by itself: while it waits for usage it looks again, and once an hour it asks Claude for the real numbers with one tiny request, because `/usage` can go on showing the old ones. `koi resume --force` does that at once, and `koi usage` shows the corrected numbers.
- T-460: describe a project's deploy environments under `commands.deploy` (command, when, health check). koi checks and shows them (`koi config ls`, dashboard, `koi doctor`) but does not run deploys yet. Only you can set them: agents' proposals and the dashboard are refused (docs/deploy.md).

## v0.10.44 (2026-12-23)
- kAI in the dashboard: Ctrl+click (Cmd on a Mac) opens a link, also one that runs over several lines.

## v0.10.43 (2026-12-23)
- kAI opens without a Claude token: Claude Code asks you to log in. `/login` in kAI also replaces the token koi passes in. Agents still need the token.
- kAI: Claude Code features that were switched off (`/feedback`, release notes, and `/buddy` after `/login`) are on; like Claude Code itself, kAI now sends Anthropic usage statistics and error reports. Agents still do not.
- kAI in the dashboard: "c to copy" copies to your clipboard.

## v0.10.42 (2026-12-23)
- A project whose settings or repository are deleted while koi runs is left out; it no longer stops the other projects or koi's own restart.
- `koi doctor` no longer reports kAI's own folder as unknown.

## v0.10.41 (2026-12-23)
- kAI: bigger text in the dashboard panel (17 px, 13 px on phones); the last line is no longer cut off; the bar at the bottom only shows with several chats; tmux keys that opened a plain shell or split the window are off.

## v0.10.40 (2026-12-23)
- kAI: `/exit` now really leaves: your terminal is back at its shell, or the dashboard panel closes, and opening kAI again continues the chat. Before, it only offered to press Enter to start kAI again.

## v0.10.39 (2026-12-23)
- Merges are tested faster: the tests related to a change now use all test cores (they ran on one, up to 6 minutes before a 2-minute full run), and are skipped as a separate step when more than 10 test files are related.
- T-432: only claude runs wait for the Claude usage gate. Projects that use only codex or a local tool never read or pause on it; `tool_limits.<tool>.runs_per_day` caps every other tool, and a usage limit hit by codex holds codex only. In a project that mixes tools, pause sentences name Claude ("Paused: Claude week usage ahead of pace").

## v0.10.38 (2026-12-23)
- Fix local AI runs: `local.wire_api` is now `responses` by default, because current Codex CLI versions refuse `chat` and every local-ai run failed. Set `chat` only with an old `CODEX_VERSION`.

- Dashboard: a **kAI** button (Ctrl+Shift+K) opens a terminal with kAI on the right of every page; the dashboard image is now rebuilt when only script, style, font or shell files change (T-455).

## v0.10.37 (2026-12-23)
- T-454: the dashboard server can start kAI, show its state and connect a browser to its terminal (`GET /api/kai`, `POST /api/kai/open`, WebSocket `/api/kai/ws`); the panel that uses it comes next. Only the dashboard's own page can open the terminal, on this computer or on a paired device, and revoking a device cuts its open terminals within seconds (docs/dashboard.md, "Who can open kAI's terminal").
- Agents may read their ticket folder and write their result folder without being refused: Claude is now told about both (`--add-dir`). Before, reviewers and planners lost turns on it in most runs.
- Dashboard: koi health alerts are one closed line above the board (open it to read them), so tickets keep the space. Telegram that was never set up is no longer an alert.
- T-431: model tiers per agent tool: `models.tools.<tool>.small|medium|large` names the models of codex (and local-ai), so routing, escalation, stage models and fallback runs pick a model of the tool that runs. A tier without a name uses the tool's own default (shown as `codex default`). `models.small|medium|large` stay the Claude models. A stage, ticket or role `model: large` means the large tier of its tool, and model and turn-cap learning is kept per tool and is off for a tool whose three tiers are not different models (docs/settings.md).

## v0.10.36 (2026-12-23)
- Merging is much simpler and cannot lose work: one merge at a time, and a solved conflict is saved in the ticket's branch at once, so a restart, failed tests or another merge never causes the same conflict to be solved twice. When tests fail after a solved conflict, the builder continues from that branch.
- T-409: answer the planner's questions in the dashboard: each open question is a row in Needs you and in the ticket view, with a text box that starts with the proposed answer (Answer, Use default) or Yes and No buttons. Held tickets say "waits for your answer since …" on the board. API: `GET /api/questions`, `POST /api/questions/<ticket>/<id>/answer` (docs/dashboard.md).
- T-430: `koi doctor` checks your local AI server when a project uses `local-ai`: it answers, `local.model` is there, agent containers can reach it, and a tiny prompt gets a reply; each problem comes with its fix. New guide for Ollama, model choice and other servers (docs/local-ai.md).

## v0.10.35 (2026-12-23)
- Merging blames nobody without a reason: merge tests that time out run again (after 3 timeouts you are asked) instead of sending the ticket back to a builder, and tests that fail on any merge run once more, alone, before the ticket goes back.
- koi waits up to 10 minutes for running merge tests before it restarts on a new version of itself, so they do not start over.
- A ticket that becomes ready, or that is next after another merge landed, starts merging at the next tick instead of within 5 minutes.
- Test sweeps run in parallel on `limits.verify_cpus`, wait while a merge is being tested, and a sweep that times out is no longer recorded as failing tests.

## v0.10.34 (2026-12-23)
- T-453: kAI's container runs a terminal server: a WebSocket on the unix socket `/run/koi-kai/term.sock` that attaches to the tmux session `kai`, for the dashboard panel that comes next. No network port is opened (docs/kai.md, "Terminal server").
- Fixed: `koi release`, `koi brain`, `koi jobs` and the dashboard's jobs view could delete the checkout of a merge while koi was testing it, so its tests failed with "file not found" and the resolved conflict was thrown away.
- When the whole test suite has to run again after an unreliable test, it runs in parallel like the first time.

## v0.10.33 (2026-12-23)
- Merge conflicts finish much sooner. Conflicts in documents (`.md`, `.rst`, `.adoc`) where both sides' changes fit together are merged by plain code, without an AI agent, even inside one long line. When tests fail after a conflict was resolved, koi runs the failed tests once more before it throws the resolution away. The conflict resolver no longer runs the whole test suite that koi runs again right after it, and a conflicted ticket gets the next free agent slot as soon as the merge before it landed.
- T-429: new agent tool `local-ai`: runs agents on your own OpenAI-compatible server (Ollama, llama.cpp, LM Studio, vLLM) through the Codex CLI, as the main `tool`, the `fallback_tool` while Claude is paused, or the tool of chosen stages. Set `local.model` (and `local.base_url`, `local.wire_api`); runs cost 0, never wait for the Claude usage gate and stop at `tool_limits.local-ai.runs_per_day`. Agent containers now reach the host as `host.docker.internal` on Linux too. `tool_limits` now also counts and stops fallback runs, and the merge-conflict resolver of a project on codex or local-ai follows that tool's caps instead of Claude's usage (docs/executors.md).
- T-408: answer planner questions in the terminal: `koi todo` lists them with their default, `koi todo answer T-3 Q1 "…"` stores an answer (without text it asks; Enter takes the default) and `--defaults` takes every default. `koi ls` and `koi status` show `waits for your answer since …`, and `koi cost --overhead` shows how often the planner asks, with re-plans and bounces before and after (docs/cli.md).

## v0.10.32 (2026-12-23)
- T-393: thinking effort per role and ticket size (`models.effort.<role>.<complexity>`, passed to Claude as `--effort`). By default small tickets and testers think at `low`, large ideas and bugs at `high` for planner and builder, everything else at Claude's own level. Runs record their effort; `koi models` and the dashboard's Models view compare success, sent-back runs, cost and tokens per level and suggest changes (docs/workflow.md).
- T-407: the planner works alone by default: it interviews itself, writes its guesses as assumptions into the ticket and goes on. Only a question where a wrong guess is costly or permanent makes that one ticket wait for you, with one notification (it says how to answer: `koi retry T-3 --note "…"`) and no timeout. An answer that differs from the default sends the ticket back to the planner, or files a follow-up ticket when the work is already done (docs/workflow.md).
- T-456: `koi init` in a terminal registers the repository with what koi detects and opens kAI, which sets up the rest with you in a chat; it also works for empty repositories (first "project skeleton" ticket), offers `git init` in an empty folder, and points to `koi chat` when the repository is already a project. Without Docker or a Claude login it says why and asks the questions as before; `koi init --yes` uses detection only, no AI (docs/getting-started.md, docs/kai.md). Also fixed: a folder name with `: `, ` #` or a line break no longer breaks the project's settings file.
- T-458: fixed a false "Docker cannot start containers" alert after koi restarted itself during merge tests. koi now stops its own test containers (merge tests, full checks, sweeps) when it stops or restarts, removes a leftover one before the same job starts, and never treats a taken container name as a broken Docker. Container names now include the project and koi install, so two projects with the same ticket or run number no longer collide.
- T-451: the `koi-kai` container for kAI (nothing opens it yet): Claude Code in tmux with `~/.koi` (writable) and every project's repository (read-only), `.env` files and their backups hidden, and a guard that stops the container when a hidden file under `~/.koi` can be read. `koi down` stops it; `koi system uninstall` also removes its image and volume. The dashboard container is recreated once: it now shares the docker volume `koi-kai-run` (docs/kai.md).
- T-452: `koi chat` opens kAI, the assistant for using koi, in your terminal: it starts the `koi-kai` container when needed and connects to its session (Ctrl-b, then d leaves without stopping it). Inside the container the `koi` command shows whether koi really runs, refuses commands that need your computer and prints what to run there, and shows secrets as hidden instead of missing (docs/kai.md).
- T-451: the `koi-kai` container for kAI: Claude Code in tmux with `~/.koi` (writable) and every project's repository (read-only), `.env` files and their backups hidden, and a guard that stops the container when a hidden file under `~/.koi` can be read. `koi down` stops it; `koi system uninstall` also removes its image and volume. The dashboard container is recreated once: it now shares the docker volume `koi-kai-run` (docs/kai.md).

## v0.10.31 (2026-12-23)
- T-457: a ticket moves to Building as soon as a role that writes code starts on it from Ideas (the `lean` workflow's builder, or a custom workflow), so the board, `koi ls`, `koi status`, the queue and Telegram agree; a planner's ticket stays in Ideas (docs/workflow.md).
- T-450: first part of kAI, the assistant for using koi: its home folder `~/.koi/kai` (brief and Claude Code settings that pre-approve only read-only koi commands) and the machine-wide setting `kai.model` (default `opus`). koi's docs now ship in the installed package (docs/kai.md).

## v0.10.30 (2026-12-23)
- Fixed: a run that ends on Claude's usage limit ("You've hit your 5-hour limit") is no longer counted as a failed attempt. koi recognises Claude's own limit signal instead of only the wording, pauses until that limit resets, and the ticket continues by itself; before, tickets used up their attempts in seconds and landed in Needs you.
- koi also reads the usage that running agents report. `/usage` can lag behind by many minutes, so koi could run past the part of the window kept for you (`billing.reserve_for_me`). When a window has just ended, koi waits a minute instead of pausing and resuming several times.

## v0.10.29 (2026-12-23)
- T-406: new setting `planner.questions` (`auto`, `never_wait`, `always_wait`) and the shared data model for planner questions, answers and assumptions; koi does not ask these questions yet (docs/settings.md).
- T-390: koi measures damage, not only success: per ticket and per model it counts reverts, bugs filed after the merge that point to the ticket (`caused_by`, or the one merged ticket the bug names), lines changed outside the files the plan named, and deleted tests. `koi cost` and `koi models` show them, and the model choice lowers a model's success rate by them (`models.learning.damage_weight`, 0 = ignore). A diff that deletes or rewrites unrelated code goes back before review (`code.max_unrelated_lines`, default 40, 0 = off) unless the agent gives a `removal_reason`. The files a builder lists after its run are not a plan: on an unplanned ticket every deleted file needs that reason.
- T-422: the dashboard shows data questions (`DATA` rows) in Needs you with Allow and Skip, and a project's Settings tab has a "Data for agents" checklist that saves `runner.mounts`. The dashboard container now gets the host's `HOME`, so `~` and secret folders such as `~/.ssh` are recognised there (docs/dashboard.md).
- T-421: projects that never chose `runner.mounts` get one "Choose data for agents" item in `koi todo`, and agents can ask for a missing data path (`data_paths` in `result.json`). `koi todo show|apply|done DATA A1` lists, allows (`--only 1,3`) or skips; each path is asked once, new ones are told at most once a day, and no ticket waits (docs/data.md).
- T-446: `koi ls --queue` (also `--json`), `/api/queue` and the dashboard's Queue tab show the merge queue: which tickets are in line for the full check and the merge, in which order, and what each one waits for.
- T-377: short reason messages. One sentence names the one cause that stops or slows koi and when it ends (`Paused: week usage over 90%. Resuming Tue 19:00.`, `1 of 2 agents: week usage ahead of pace. Full speed when it catches up.`), the same in `koi status`, the dashboard, the Queue tab and Telegram. Limits read the same way (`3 of 5 agents: role limits, 5 tickets wait.`). The numbers and settings stay in `koi usage`, the queue's Waiting list, the speed panel and the new API fields `speed.detail` and `now.limit.detail`.

## v0.10.28 (2026-12-23)
- Dashboard: a project's Settings tab is now grouped by the places koi adapts to the project (Commands, Gates, Rules, Data, Knowledge, Tools, How koi runs) and marks values koi worked out from the repo as `detected`.

## v0.10.27 (2026-12-23)
- Reviews no longer run out of turns: the `lean` review stage uses the learned turn cap instead of a fixed 10, and the reviewer starts at 25 turns (was 15). The reviewer may run read-only commands (`cat`, `ls`, `grep`, `git status`, ...) and the project's own `commands.verify`; roles without the whole shell are told in their prompt which commands they may run. `koi doctor` warns when at least half of a role's last 10 runs ran out of turns or had 3 or more commands refused.

## v0.10.26 (2026-12-23)
- T-410: `koi status`, `koi ls --queue`, Telegram and the dashboard name the limit tickets really wait for, with its numbers and setting (`Role limits: planner 1/1, programmer 2/2 (roles.<role>.max_parallel)`), instead of "No ready work" or "No free agent slot". A full check waiting for `limits.max_checks` is no longer shown as running or counted as an agent.

## v0.10.25 (2026-12-23)
- T-399: a run's repo copy, data snapshots and home folder are now removed on every ending, also when koi hits an error while processing the run or the run fails to start; its commits are saved first. At startup koi removes copies left behind by earlier ended runs.

## v0.10.24 (2026-12-23)
- T-397: a `T-*.md` file without a header or `id`, with an `id` that does not match its name, or with the number of another ticket is reported as a broken ticket (`koi status`, dashboard banner, `koi doctor`) with the file name and its own fix, never shown as an empty card that says "not found".


## v0.10.23 (2026-12-23)

- T-423: new settings `runner.app_command` and `runner.app_url`: the Docker runner starts the project's app inside the agent container before each agent run, so the agent can open it with `koi-shot` (no port is published; docs/data.md).
- T-364: `koi system brain maintain` (and the periodic brain upkeep) ignores `[[links]]` inside code and corrects the paths of moved or renamed files in the map notes from git, without AI; only paths with no single clear target still need attention. It now lists each fix, and role prompts tell agents to update notes that name files they move or delete.

## v0.10.22 (2026-12-23)

- T-316: a long unbroken word in a ticket title no longer pushes the Close button off the ticket drawer, and `koi-shot` screenshots show panels after their slide-in or fade has finished (before, a drawer opened by `--click` looked cut off at the right edge).
## v0.10.21 (2026-12-23)
- T-315: the dashboard ticket drawer links a pull request only when its address starts with `http://` or `https://`; any other value (such as `javascript:`) is shown as plain text.

## v0.10.20 (2026-12-23)

- T-417: ticket proof is now visible: `koi show` has a Proof section, the dashboard ticket view shows proof images and text (or why there is none), and board cards carry a `proof` / `no proof` badge.
- T-282: `koi init` and `koi doctor` now find the test command in multi-line `run: |` blocks of CI files (same parser as CI detection), including `\` continuation lines, and GitLab files with custom tags such as `!reference` are read.

## v0.10.19 (2026-12-23)

- T-414: **behaviour change:** projects without a `workflow:` key now run `lean` (one builder session and a cheap diff review, no tester run). Set `workflow: standard` to keep planner → programmer → reviewer → tester; tickets in flight finish, and koi records a one-time notice.
- The check and verify commands are now `commands.check` and `commands.verify` (their own "Commands" settings section); the old names `git.check_command` and `git.verify_command` keep working in files, `koi config` and the dashboard.

- T-419: agent runs now get the data in `runner.mounts` (copies for snapshots, binds or links for `ro`/`rw`, listed in `ctx/data.md`), and `koi doctor` warns about risky mounts and slow copies. The copies are deleted when the run ends or fails to start.
- T-413: each ticket records the pipeline (workflow) it started in, and `koi cost --overhead` (and the dashboard overhead panel) compares pipelines by cost, runs, bounces and reverts per finished ticket.
- `koi init` and `koi project add` find the databases and data folders a project uses (no AI) and ask once which ones agents may use, saving `runner.mounts`; `--yes` accepts them all.
- T-412: new opt-in workflow preset `lean` (`workflow: lean`): one `builder` session takes a ticket from idea to a checked branch, then a small-model diff review, then merge. New role settings `roles.builder`. `standard` is unchanged and stays the default.

- T-416: koi now enforces proof before review (`proof.mode`, default `require`): a coding run without proof in `out/proof/` / `out/shots/` or a `no_proof` reason counts as a failed attempt; reviewer and tester see the proof in `ctx/proof/`, and agent prompts say how to run the product.
## v0.10.18 (2026-12-23)
- T-418: new settings `runner.mounts`, `runner.mount_copy_max_mb` and `runner.mounts_rw` (per project only) and `koi/mounts.py`: the core that lets agents use real data. Secret paths are refused, `rw` needs approval, and snapshots (SQLite backup, reflink copy, size cap) are made per run. Not wired into the runners yet.
- T-424: `koi config ls` groups settings into the six places (`--place P` shows one) and marks values koi works out itself (the check command) as `detected`.

- T-403: `koi doctor` checks the binary and login of every non-Claude tool in use, including `fallback_tool`, and gives the exact fix (the image build command, or `codex login` / `OPENAI_API_KEY`).
- Codex runs work with the default model tiers (Claude names are no longer passed as `--model`), a failed `fallback_tool` run now waits for the primary tool, and end-to-end tests run codex stages with a fake CLI (`docs/testing.md`).
- T-415: proof store (`koi.proof`), `proof.mode` / `proof.run_command` / `proof.url` settings and role texts: agents run their change like a user and leave proof in `out/proof/` or a `no_proof` reason (part 1 of T-386; nothing enforces it yet). An unquoted `off` in `proof.mode` / `issues.mode` yaml now loads as `off`.

## v0.10.17 (2026-12-23)
- T-445: waiting full checks and ready merges follow one order (bugs and hotfixes, then priority, then number), and nothing lands that would spoil a running check: overlapping merges wait for it, and with `limits.max_checks` above 1 only tickets with different files are checked side by side.
- T-411: new `builder` (plans, builds, runs and checks one ticket, or splits a large one) and `diffreview` (cheap final-diff add-on after `reviewer`) role prompts, used by the `lean` workflow preset.

## v0.10.16 (2026-12-23)
- T-405: the agent-image functions moved from `lifecycle.py` to `agent_images.py` (no behaviour change; `lifecycle` re-exports every name).

## v0.10.16 (2026-12-23)
- T-402: each tool gets its own login in a run: codex runs get `OPENAI_API_KEY` (by name) and the host `~/.codex/auth.json` (or `$CODEX_HOME`) read-only (mounted in Docker, symlinked locally) instead of Claude's secret. `OPENAI_API_KEY` joins the secrets list; `koi doctor` accepts the auth file.
- T-392: the planner investigates bugs first (reproduce, logs, git history, root cause with evidence). Findings go into the ticket as `## Investigation`; the fix needs a regression test, an unreproducible bug gets diagnostics, and `resolution: not_a_bug` closes a ticket straight to done.

## v0.10.15 (2026-12-23)
- T-444: a passed full check is kept when the work branch moves: the check runs on the merged tree, a running check's branch is not refreshed, and only overlapping non-union files make koi test again.

- The same pause now shows the same time in the dashboard queue and banner: stored and API texts carry UTC timestamps that the browser formats; the CLI and Telegram show local time (T-440).

## v0.10.14 (2026-12-22)
- T-439: the dashboard can show times inside server sentences in the browser's timezone, and the dashboard container now gets the host's timezone (`TZ`) instead of running in UTC.

## v0.10.13 (2026-12-22)
- T-427: dark theme: dropdown options and every dialog follow the theme (white-on-white popups in dark are gone); a queue reason no longer gets the white QR box (`.qr` is now `div.qr`); `color-scheme` per theme stays as it was.

## v0.10.12 (2026-12-22)
- T-376: an agent's bad YAML never crashes koi or loses the run: unquoted `key: a: b` front matter values are repaired as text, unreadable planner ticket files fail the run (`bad_output`, file and line), and an error while finishing a run keeps it (`finish_error`) and asks a human.

## v0.10.11 (2026-12-22)
- The agent image uses Claude Code 2.1.355: the `sonnet` and `opus` aliases now run Claude Sonnet 5.6 and Opus 5.6 (same prices as 5.5); `haiku` stays Haiku 5.5. Rebuild with `koi system image build`.
- T-401: the agent image carries every configured tool. `tool`, `fallback_tool` and stage tools in config decide the image's tools (union with the image's `koi.tools` label, never dropped); `koi system image build` without `--tools` uses them, the `image_rebuild` job and `koi update` rebuild with them, and the dashboard banner names a missing tool and the full command.

## v0.10.10 (2026-12-22)
- T-395: `koi doctor` checks the CI runtimes where `koi ci-check` runs (inside the agent image with the docker runner; python versions uv can fetch count as available), not on the host. Full checks keep uv's pythons and pip's downloads in `~/.koi/state/cache/ci` instead of downloading them every time. The code size check skips files marked `linguist-vendored` or `linguist-generated` in `.gitattributes` (the bundled ui-ux-pro-max skill is marked). Ticket header parsing moved to `frontmatter.py`.

## v0.10.9 (2026-12-21)
- T-391: faster koi commands and dashboard board: ticket headers are parsed with libyaml's C parser when installed (about 8x faster, same result) and cached by their text; `koi status` 1.1 s to 0.25 s, the board API 0.59 s to 0.08 s. Show done / Hide done and the autogenerated filter no longer reload the project from the server.

## v0.10.8 (2026-12-21)
- T-383: terminal output like a Linux tool. Every command prints plain ASCII (no icons, emoji, arrows or em dashes), docker-style tables and `Key: value` blocks, local `YYYY-MM-DD HH:MM` times and short token counts. `koi status` is a summary (agents, usage, tickets, needs you, warnings) plus the tickets in flight and recent events (`-a` lists every open ticket); `koi show` is kubectl-describe style with DECISIONS and RUNS tables; `koi logs` has a run header and `init/say/tool/error/result` prefixes; `koi doctor` is a STATUS/CHECK/DETAIL table plus a `To fix:` list; `koi usage` is a table of windows with the pace; `koi cost` shows the top 10 tickets (`-a` for all, new `--json`); `koi models` shows what koi picks now and the judged scores (`-a` for all; the overhead report is only in `koi cost --overhead`); `koi todo -v` adds why and how. Empty results are a note on stderr. Telegram and the dashboard keep their wording.

## v0.10.7 (2026-12-21)
- T-210: a new, smaller command line, laid out like docker's. `koi -h` groups it: common commands (`status`, `up`, `down`, `idea`, `ls`, `show`, `logs`, `edit`, `retry`, `pause`, `resume`, `todo`), management (`project`, `config`, `workflow`, `role`, `mcp`, `skill`, `job`, `dash`), reports (`usage`, `cost`, `models`, `digest`) and system (`init`, `release`, `doctor`, `update`, `system service|image|brain|issues|ci-check|uninstall`). `koi` alone shows the status. New: `koi ls` (tickets with what each one waits for; filters, `-q`, `--json`, `--queue`), `koi edit` (priority, kind, title, status, like the dashboard), `koi todo` (Needs you), `koi idea --ready/--depends/--details-file`, `koi show -n N` with merge timing and resolver cost. Every noun group takes `ls`/`rm` (and `list`/`remove`). Every older name (`goal`, `new`, `why`, `queue`, `done`, `move`, `actions`, `jobs`, `skills`, `service`, `image`, `brain`, `issues`, `ci-check`, `uninstall`) still works, hidden from help; messages now name the new commands. Fix: `koi ci-check --cpus N` (the full check with the local runner and koi on PATH) was refused.
- T-373: `koi mcp usage [NAME] [--period] [--json]` (per server/tool totals, unused-server hints) and an MCP line in `koi cost`; code in `src/koi/mcp_report.py`.

## v0.10.6 (2026-12-21)
- T-371: internal: split mcp_cli.py (`koi mcp assign` and `koi mcp import` moved to `mcp_assign_cli.py` and `mcp_import_cli.py`; no behaviour change).
- T-372: koi records MCP usage per run in SQLite (`mcp_run`, `mcp_calls`: calls, errors, estimated result tokens, schema tokens x turns); `ProbeResult.schema_tokens`.
- Dashboard: MCP health dots, last error with hint and a Test now button on the MCP page, dots on workflow stages (`/api/mcp/health`, `POST /api/mcp/<name>/test`) (T-370).
- T-369: engine MCP gate: a run whose stage uses MCP servers waits for a fresh ok health check (probes run in the background pool; `mcp.health_on_down: fail` sends the ticket to needs_human), servers are re-checked every `mcp.health_interval_min`, and the owner gets one notice when a server goes down and one when it works again.
- T-368: `koi doctor` MCP checks run real probes (`mcp <name>`: ok, or down with a concrete fix); code moved to `src/koi/mcp_doctor.py`.
- T-367: `koi mcp test [NAME]` and `koi mcp status` (latest MCP health per server, kept in the project store); `koi mcp add/edit` probe the server afterwards (`--no-test` skips); new `mcp.health_*` settings.

## v0.10.5 (2026-12-21)
- T-366: `koi.mcp_probe.probe()`: token-free MCP health check (initialize + tools/list over stdio, http, sse) returning a structured `ProbeResult`; no CLI/dashboard yet.
- `koi doctor` has a `runtime parity` check (T-357): the CLI, the running supervisor (`code_hash` in `state.json`) and the koi-dash container must run the same code; a mismatch is a health alert (and a bug ticket on koi's own project), re-checked ~5 min after every release and self-update.
- Docs: README split into `docs/` pages (T-311)
- T-352: web split 4/4: POST actions, settings, skills, MCP, workflow and role handlers moved out of `web/server.py` into `web/api_actions.py`, `api_settings.py`, `api_mcp.py`, `api_workflow.py`; `server.py` is now routing only (no behaviour change; names still importable from `koi.web.server`).
- T-356: brain note `Runtimes.md` (every place the code runs) is copied into every run's context; planner, programmer, reviewer and tester prompts require naming and testing every affected runtime.
- T-351: web split 3/4: the dashboard read views moved out of `web/server.py` into `web/common.py`, `web/api_board.py` and `web/api_activity.py` (no behaviour change; names still importable from `koi.web.server`).

## v0.10.4 (2026-12-20)
- T-365: a pause now says so everywhere: `koi status`, `koi queue`, `/api/queue`, `/api/overview` and the dashboard name the cause (week/session pacing, usage limit, API budget, you), its numbers and when it ends, also after a restart; `No ready work` only when no ticket is ready (otherwise `Held back`).

## v0.10.3 (2026-12-20)
- T-355: no-AI file size check (`code.max_file_lines`, `code.max_test_file_lines`, `code.size_exclude`): files a ticket grows past the limit get a coordinator note for the reviewer and a `size` decision before review; `koi doctor` warns about files over the limit. Never blocks.
- Internal: koi.css split into `web/static/css/` (tokens, base, components, views), served as one bundle by `web/assets.py` (T-311); the page script moved from `index.html` into `web/static/js/` (core, home, board, ticket, settings, workflow, mcp, main), served as `/app.js` behind the pairing gate (T-350)
- T-354: default role prompts state the "small, focused files" rule (`code.max_file_lines`, 400 lines by default): planner, programmer, uiux and reviewer follow it.
- Engine split 6/6 (T-345): scheduler, model choice and runner gate moved into `engine_parts/schedule.py`, `models.py`, `gate.py`; `engine.py` is under 500 lines; new `docs/architecture.md` (no behaviour change).

## v0.10.2 (2026-12-20)
- Engine split 5/6 (T-344): run lifecycle, stage outcomes, checks and verdicts moved into `engine_parts/` mixins (no behaviour change).
- Internal: koi.css split into `web/static/css/` (tokens, base, components, views), served as one bundle by `web/assets.py` (T-311)
- T-348: CLI split 2/2: `koi config`, `koi role`, `koi workflow`/`mcp`/`skills` handlers and the argument parser moved into `koi/commands`; cli.py is a small hub (no behaviour change).
- T-343: engine split 4/6: merge queue and merge completion moved verbatim into `engine_parts/merge.py` and `merge_complete.py` (no behaviour change).
- T-363: `koi brain maintain` and the periodic brain upkeep split existing oversize notes (index + sub-notes) and archive old Log/Decisions entries without AI, report `split N` and record a `brain_split` event; role prompts explain the note tree.
- T-362: brain notes are never rejected for size: a note over `brain.max_note_lines` is split into an index and sub-notes when staged (`brain_split` event, shown by `koi why`), `Log`/`Decisions` are archived to `Log YYYY-MM` / `Decisions YYYY-MM` after a merge (`brain_archived`), a re-split replaces its own earlier sub-notes and their descendants (staged and live; matched by the `split` tag and `Up:` line, never by name prefix alone), and agents get the sub-notes of their areas in `ctx/brain/`.
- Internal: CLI handlers moved to `koi/commands/` (T-311, T-347); `koi.cli.cmd_*` still works.

## v0.10.1 (2026-12-20)
- T-358: out of turns now escalates: the last allowed attempt of a stage always runs one tier up (any `max_attempts`/`escalate_after`), a stalled run (out of turns, no progress) moves the next run one tier up, a re-plan after stalls keeps that tier floor, and `koi why` says which happened.
- T-342: refactor only, no behaviour change: the conflict resolver, ship groups/publish/identity and hotfix lane methods of `Engine` moved into `engine_parts/resolver.py`, `shipping.py` and `hotfix.py`.


## v0.10.0 (2026-12-20)
- T-361: `src/koi/brainsplit.py` (pure, not wired in yet): `split_note` splits oversize brain notes into an index plus sub-notes, `archive` moves older Log/Decisions entries into dated archive notes, `fix_section_links` repoints `[[Note#Heading]]`; brain note names now allow `Brief - <Part>`, `Decisions YYYY-MM` archives, `... part N` and longer `Map - ...` names, and `check_note(check_size=False)`.

- Dashboard: a Queue tab next to Board and Dependencies (Now sentence, pipeline strip, running/next/waiting with reasons) and a "Now + next 3" card on Home.
- Add `koi queue [--json]` and `GET /api/queue?project=<n>`: show the saved queue snapshot (running, next up, waiting with reasons) without AI.
- Internal: engine split into `koi/engine_parts/` (T-311, T-340, T-341).
- Queue snapshot: every `ready_to_merge` ticket now says why it is not merged (merge lane, slots, verify, resolver, `ships_with`, auto_merge off, Docker) and release holds appear as global `blocks: release` reasons (T-330).
- Add the queue reason contract: every rule that holds, skips or limits a start records a structured reason, and koi saves a queue snapshot (rank and reasons per ticket) under store key `queue` every tick (T-329).
- Always say why koi is not at full speed: one sentence with cause, numbers, effect and way back in the Home card, top-bar pill, board header, `koi status` and Telegram; click/tap opens a details panel with both usage windows and the settings to change; "no total agent cap" removed from the header (T-299).

## v0.9.0 (2026-12-19)

- Show resolver effort: `koi why` and board cards print `resolver runs N of M ($cost)`, and `koi cost --overhead` plus the dashboard overhead panel show weekly resolver spend and redone resolutions (T-309).
- One ticket sheet for tickets, runs and commits: plain-word sections, a Details fold for ids, a scroll-progress line, a focus trap, and focus returned on close (T-258, T-286)
- Add ping-pong guard: tickets that conflict twice on the same files land together or back-to-back, and new work on those files waits (T-308).
## v0.8.0 (2026-12-19)
- Fix: two releases at once (manual `koi release` and the automatic one) no longer wipe each other: a release lock (second caller: "a release is already running"), a unique scratch checkout per release, stale locks cleared (T-338).
- Add ping-pong guard: tickets that conflict twice on the same files land together or back-to-back, and new work on those files waits (T-308).

## v0.7.5 (2026-12-19)
- Internal: one scheduler loop: removed the unused single-project loop (`Engine.run_forever`, the `Engine.schedule` duplicate); `Engine.tick` now runs a one-project `koi up` tick so tests exercise the real path (T-339).

## v0.7.4 (2026-12-19)
- Fix: infrastructure failures (could not start, Docker down, run lost 3x to a restart) never count as model failures: no attempt, no escalation, no kept floor; 3 in a row ask a human (never the planner); on start koi drops floors that came only from such failures; `koi why` shows both (T-335).
- Light mode: top bar and side menu are light (frosted cream, ink text, coral active item) instead of navy (T-314).

## v0.7.3 (2026-12-19)
- Fix: a resolved merge survives a koi restart (no second resolver run), and automatic releases wait while a conflict resolver works or a merge is parked for it (T-336).

## v0.7.2 (2026-12-19)
- Fix: the dashboard shows the real koi version instead of v0+unknown (the image gets a `_version.txt`), and a release that only bumps the version rebuilds the dashboard image (T-333).

## v0.7.1 (2026-12-19)
- Fix: `koi up` (the supervisor loop) skipped 12 of the per-project loop steps: waiting full checks only started when another tester passed (Testing piled up), and config reload, Telegram commands, outcome alerts, the issue mirror, idle work, broken-ticket reports and the daily digest never ran. Both loops now run one shared step list (`Engine.tick_steps`), with a guard test.
- T-305: koi alerts when a routine (e.g. the full check, "CI parity not verified") ends unverified/skipped/failed `auto_ideas.outcome_streak` (3) times in a row (health alert; ticket on koi's own repo only); `koi doctor` smokes the `koi ci-check` command where koi runs it. The alert is checked every tick, also while koi runs (not only when paused).
- The conflict resolver starts only for the ticket at the head of the merge queue (never from a branch refresh), and each ticket gets at most `limits.max_resolver_runs` (default 3, 0 = unlimited) resolver runs, successful ones included; at the limit it merges first without one and a remaining conflict goes to a human (T-307).

## v0.7.0 (2026-12-19)
- Add: koi remembers tested conflict resolutions with git rerere (per-project `rr-cache` under `~/.koi/state/projects/<p>/`) and replays them without the resolver when a merge is redone; `koi cost --overhead` shows "Resolver runs saved" (T-319).
- The slow-down text matches what is running: `Slowed to A of M agents: …` while the running agents fit, `Slowing down: R agents running, no new agent starts until N finish …` when more run than allowed, `Pausing: the R running agents finish, then koi waits until …` at zero allowed, `Paused: …` when idle; same wording in `koi status`, the dashboard, Telegram `/status` and the pacing decision; R counts agents across all projects sharing the subscription budget (T-298)

## v0.6.17 (2026-12-18)
- Docker failing inside a test command (`docker run` exit 125 with a daemon error) no longer bounces the ticket: merge, hotfix and full-check runs close the Docker gate, keep the ticket where it is and wait for the gate to open; `koi release` fails with "Docker cannot start containers" and makes no tag (T-322).

## v0.6.16 (2026-12-18)
- Fix: a test command with leading env assignments (`PYTHONPATH=src python3 -m pytest -q`) is recognised as pytest, so merge verifies and releases use xdist and related-first for it too (koi's own merges ran serially).
- Faster releases: the release's test run gets the merge verify's CPUs (`limits.verify_cpus`) and pytest-xdist when installed, instead of running serially on an agent's CPUs (~9 min on koi itself).

## v0.6.15 (2026-12-18)
- Faster full check: one at a time (`limits.max_checks`, default 1) with the merge verify's CPUs instead of an agent's 2; `koi ci-check` runs the CI python versions side by side and uses pytest-xdist when installed (`--cpus N`); a timed-out check is retried without AI instead of going back to the programmer. koi's own CI and dev extras use pytest-xdist (`-n auto`).

## v0.6.14 (2026-12-18)
- Fix: a resolved, tested merge survives a moved base (the new base is merged into it, no second resolver run, tests re-run only on overlapping files), and auto-release waits while a merge is in flight (T-318).
- Fix: finish-before-starting (T-300) now runs under `koi up`: the supervisor scheduler retries parked merges and reserves the resolver's slot (across projects, within `max_agents_total`) before any other start, uses the same bug-first order as a single project, and a test guards that `Engine.schedule` and `Supervisor.schedule` keep the same steps (T-323).

## v0.6.13 (2026-12-18)
- A broken Docker no longer fails tickets: an `InfraError` on run start records the run as `infra`, keeps the ticket untouched, closes the machine-wide Docker gate (no starts on any project, one alert, shown in `koi status`/dashboard), probes with backoff (1, 2, 4, 8, then 15 min) and resumes by itself with one notice; see `docs/docker-gate.md` (T-321).

## v0.6.12 (2026-12-18)
- Docker infrastructure failures are told apart from ticket failures (`src/koi/runner_health.py`): `DockerRunner.start` removes the `Created` container of a failed start and raises `InfraError` for daemon, networking, image, disk, permission, cgroup or runtime errors; a probe, a cleanup of failed koi containers and a machine-wide gate file (`state/runner-gate.json`) are ready for the engine; `koi doctor` gains `container start` and `kernel modules` checks (T-320).

## v0.6.11 (2026-12-18)
- The full check (`koi ci-check`) really runs on the docker runner: koi mounts its own package read-only into the check container and runs `python3 -m koi.ci_parity` (LocalRunner falls back to it when `koi` is not on PATH); a CI Python the machine lacks is fetched with `uv python install` when `uv` and the network are available, else exit 4 as before (T-304).

## v0.6.10 (2026-12-18)
- Fixed: `koi --version` and the dashboard header show the real version (read from `pyproject.toml`, the only file a release bumps), and the ticket drawer no longer shows "null": it has a summary of the set fields and a collapsed raw ticket without empty header keys; the drawer, Release tab and overhead panel no longer print "null" for empty parts (new `fill()` helper) (T-139).

## v0.6.9 (2026-12-16)
- Dashboard Runs, History, Models and Maintenance share one list-row component: tables at 768 px and up, stacked labelled rows on phones; success and re-read meters fill on view; pond-shaped empty states (T-259).
- Merging cards on the dashboard show the merge queue stage (preparing, tests running, waiting for resolver, landing) and a "no AI" tag while no resolver or programmer took part; the engine marks the ticket being pushed in `state.json` ([T-294]).
- The turn cap of a run is learned per role and complexity (`limits.learn_turns`, `limits.max_turns_cap`; role `max_turns` is the floor, a stage `max_turns` wins); out-of-turns runs no longer lower a model's score, a model that keeps running out of turns is not routed down to, and `koi models` shows the count (T-281).
- Board on a phone shows one stage at a time (swipe or the Stage selector); cards show the stage name and a blocked marker (T-258).
- Merge step timings (`fetch_merge`, `verify`, `push`) are recorded in the merge decision and shown by `koi why` and the dashboard drawer; `koi cost --overhead` reports the verify minutes saved by reusing a koi check (`verify_saved_min` in JSON) (T-270)
- Dashboard Maintenance tab lists every routine as a card with a status chip (ok/off/failing/never ran/overdue), schedule, last/next run, result or error, the off reason with a link to its setting, and a confirmed "Run now" only for runnable routines (T-263)

## v0.6.8 (2026-12-16)
- T-297: tighter week pacing: `billing.pace_week_full` (0.05) and `billing.pace_week_slow` (0.10) replace `pace_margin_week` (still read); `koi usage` shows `week: 38% used, 14% passed, 24 ahead (limit +10)`.

## v0.6.7 (2026-12-16)

- T-300: finish before starting: parked conflict resolvers are retried before any new start and reserve the next free slot; `limits.max_merging` (default 2) holds new builds while more tickets wait in Merging; an integrate conflict on a ticket in Merging starts the resolver path at once.

## v0.6.6 (2026-12-16)
- koi's own problems (failed doctor checks, stale agent image, usage format) are alerts in `koi status`, `koi doctor` and the dashboard, never tickets on your project; only koi's own repo files them as ideas (doctor failure priority 2, warning 3). Digest and doctor list the ideas filed; board cards get an `auto` badge and a remembered hide filter above the board (T-267)
- Merge queue landing: when the base tip moved (or a push was rejected as non-fast-forward) koi re-merges on the new tip without AI; if the files it changes do not overlap what landed meanwhile (or the merged tree equals the tested one) the green test result is reused, otherwise the tests run again, and the resolver is called only on a real new conflict. Never pushes an untested tree ([T-293]).
- Ready tickets are prepared for merging in parallel (up to `limits.max_background`, and not on an overloaded machine): each merges the base tip in its own workspace and runs its verify in its own container; pushes still happen one at a time, and a prepared merge whose base moved is prepared again ([T-292]).

## v0.6.5 (2026-12-16)
- Dashboard palette is now really the pastel koi carp one in both themes: soft navy pond, pastel coral, gold, cream and jade (dark); off-white paper with a navy top bar and side menu (light); no raw colours left in components or logo SVGs, all text pairs AA and test-checked; the favicon uses the palette, done tickets use a `--done-text` colour instead of opacity (AA), and the light-theme header project picker is readable again (T-276).
- Dashboard Settings views restyled for phones (T-260): plain labels first with the raw key in a "Details" line, the origin badge next to the label, a save bar that stays in view (desktop) plus a Save at the end of the form, a visible saved or error line, 44 px controls at every width, the Settings place scrolls as one page, Phone access is the last section, and clearing a secret or revoking a phone asks first.

## v0.6.4 (2026-12-16)
- T-290: model escalation is per stage and role and decays one tier per success; re-plans floor only the failing role after a model-quality failure; escalated and out-of-turns runs no longer teach the learned stats; model reasons name the real cause; `koi cost --overhead` shows opus share and escalation cost.
- Idle koi files ideas from project signals once an hour: brain warnings, tickets stuck in needs_human, expensive runs and bounce areas, merge-conflict hot spots; done ideas are not re-filed (T-266)

## v0.6.3 (2026-12-16)
- A merge that waits for the AI conflict resolver (paused, no slot, budget) is parked and no longer blocks other ready tickets: bugs/hotfixes merge first, then clean merges, then conflicted ones; `koi status` shows the wait and logs say "merged while T-x waits" ([T-291]).

## v0.6.2 (2026-12-16)
- `koi image build --tools claude,codex` installs only the listed agent CLIs (`KOI_TOOLS` build arg, default claude); `koi workflow edit --stage ID --tool NAME` sets a stage's tool; the dashboard Workflow page has a Tool dropdown per stage, `koi workflow show` a TOOL column ([T-099]).

## v0.6.1 (2026-12-16)
- Dashboard Settings has a **Skills** section: each skill (source, description, tokens) and each role's list, machine-wide or per project, saved one role at a time (`GET /api/skills`, `POST /api/skills/roles`); the raw `skills.roles` map no longer shows as a text field (T-245). On a fresh install the section shows the bundled default (uiux: `ui-ux-pro-max`) that runs get; a body without `skills` is refused instead of clearing the role (T-245).


## v0.6.0 (2026-12-16)

- Empty `git.check_command` is now auto: `koi ci-check` when CI is found, else `git.verify_command`; the merge skips its verify when the check ran it green (`covers`); exit 4/127 means parity not verified and never bounces the ticket (T-279).
- Add `koi ci-check [--ref HEAD]` (`koi.ci_parity`): CI parity for any repo using `koi.ci.detect_ci`, one run per available runtime version, exit 4 when a CI runtime is missing; `scripts/ci_check.py` is now a wrapper.
- New `koi.ci` detects CI test/install commands and runtime versions from GitHub/GitLab CI files without AI; `koi doctor` shows verify and check commands with their source and warns about missing CI runtimes; `Detected` gains `check_command`/`check_source` (T-277).
- Fix: a run that runs out of turns (any role, with or without commits) is continued by a fresh run of the same role and model instead of failing; no attempt is counted and the tier does not rise, until 3 continuations or 2 without progress (T-280)

## v0.5.23 (2026-12-16)
- Fix auto-release: a ticket whose parent still has open tickets waits without asking the small model (bugs and idle still release), the model sees only the `## Unreleased` lines and is never asked with none, and `koi why release` shows the exact input of each release check.

## v0.5.22 (2026-12-16)
- `koi issues sync` pushes every ticket to the issue mirror now and prints counts; `koi doctor` has an `issues` check when the mirror is on; README documents the mirror, token scopes and labels (T-225).
- `koi jobs list` shows all routines with status chip and off reasons (`--json`), `koi jobs show NAME` adds history; `koi doctor` warns and the digest lists overdue, never-ran or failing routines (T-262).

## v0.5.21 (2026-12-16)
- Dashboard Home: a status card (running / paused / waiting and why, next up, last release), agents shown as small swimming koi with role, ticket and elapsed time, Needs you always visible with a lily-pad empty state, and the idea box, sweeps, events and add-repo moved to a side column; all motion is CSS only and off under reduced motion (T-257)

## v0.5.20 (2026-12-16)
- Faster merge verify: `limits.verify_cpus` (default half the cores) sets the verify container CPUs, pytest verify commands use xdist `-n` when installed (serial fallback) and run the related tests first (`git.verify_related_first`) (T-269)

## v0.5.19 (2026-12-16)
- Agents of the last AI stage can report `followups` in result.json; koi files them as autogenerated ideas (T-265).

## v0.5.18 (2026-12-16)
- T-261: routines registry (`koi.routines`): every no-AI routine reports last/next run and why it is on or off; engine routines record their runs (no behaviour change).

## v0.5.17 (2026-12-16)
- `issues.mode: mirror` wires the issue mirror into the engine: one issue per ticket, updated on creation, status changes, run start, merge, release and needs_human; new `issues.*` settings and GITEA_TOKEN/GITLAB_TOKEN (T-224)

## v0.5.16 (2026-12-16)
- Dashboard shell: the 11 project tabs and the long main page are regrouped into five places (Home, Board, Activity, Insights, Settings) with a sidebar (wide), a rail (tablet) or a bottom tab bar (phone), hash links like `#/board` or `#/activity/runs`, a project selector in the header and a skip link; the closed run drawer is no longer reachable with Tab (T-256)

## v0.5.15 (2026-12-16)
- Autogenerated ideas core: `auto_ideas.*` setting, `koi-autogenerated: ` tickets with priority table, dedupe and caps; test sweeps file through it (T-264).

## v0.5.14 (2026-12-16)
- koi runs the full test suite once after the tester passes (background job, no AI, no agent slot); merge reuses the result when the merged tree is identical; agents run only related tests (T-268)

## v0.5.13 (2026-12-15)
- Test sweeps and the solo lane are on by default; set `sweep.enabled: false` / `lane.solo: false` to turn them off. Hotfix tickets never take the solo lane; `koi doctor` shows where each value comes from (T-254).

## v0.5.12 (2026-12-15)
- Dashboard design system: one stylesheet `koi.css` (tokens, light + dark with a theme toggle, base components, pure-CSS motion presets) shared by the dashboard and the pair page (T-255)

## v0.5.11 (2026-12-15)
- Test sweeps run in the background pool, one at a time, so a long sweep no longer blocks the engine loop (T-253).

## v0.5.10 (2026-12-15)
- T-250: test pins koi-shot's "playwright missing" exit 3 so the smoke test skips cleanly in the agent image

## v0.5.9 (2026-12-15)
- An agent image built before the `koi.browser` label is no longer taken to have no browser: koi probes it for `koi-shot` (once per image id), `koi doctor`, `koi status` and the dashboard report the missing label, and the `image_rebuild` job rebuilds it so the label appears (T-246).

## v0.5.8 (2026-12-15)
- The dashboard follows koi: its container no longer restarts at boot (`--restart no`; older containers are switched on the next `koi up`/`koi dash`), `koi down` stops it, and the header says "koi is not running: start it with koi up -d" in a warning colour (T-249).

## v0.5.7 (2026-12-13)
- Issue mirror core: `issue_map` table and `koi.issues.mirror.Mirror` (render, debounce, backoff retry, marker safety; not wired into the engine yet) (T-223).

## v0.5.6 (2026-12-13)
- `koi skills list|add|remove|assign` manage skills from the terminal (token cost per skill, `--json`, `assign -p NAME`), and `koi doctor` shows the skills each role gets and flags broken ones (T-243).

## v0.5.5 (2026-12-12)
- T-244: bundled `ui-ux-pro-max` skill (MIT, v2.15.0, see `NOTICE`) assigned to the `uiux` role by default; its `SKILL.md` examples run `scripts/search.py` from the skill folder.

## v0.5.4 (2026-12-12)
- Agents are told whether the docker agent image has `koi-shot`: a line in the user prompt (nothing for the local runner, a missing image, or when the image cannot be inspected) (T-229).

## v0.5.3 (2026-12-12)
- koi rebuilds a stale agent image itself in the background (idle job `image_rebuild`: temporary tag, then retag; the old image keeps working, a failed build is logged and retried later); uiux and tester runs wait while that rebuild is due (T-228).
- `koi image build` also labels the image `koi.browser`; `koi doctor` ("agent image current"), `koi status` and the dashboard warn when the agent image is older than the code (T-227).

## v0.5.2 (2026-12-12)

- Skills core: bundled and user skills (`SKILL.md` folders) assigned per role (`skills.roles`) or workflow stage (`skills:`), copied into each run's `ctx/skills/` and listed in its prompt (T-242)
## v0.5.1 (2026-12-12)
- Human actions: an action that is similar to an open one on the same ticket (same setting, word-set Jaccard ≥ 0.6) is merged into it with a `roles` list and the log says "A1 also needed by tester", instead of a new id and notification (T-230).

## v0.5.0 (2026-12-12)

- Add an optional solo lane (`lane.solo`, off by default; `lane.solo_review`): small, normal-risk tickets are built by one programmer run and skip the reviewer; medium, large and sensitive tickets keep the full pipeline. Editable with `koi settings`.
- T-240: each agent stage gets `ctx/stages.md` (trimmed summary of earlier stages, max 40 lines) and `ctx/skeleton.md` (code outline of the touched files, max 150 lines), mentioned in the user prompt; no AI.

## v0.4.4 (2026-12-12)

- Fix: a merged ticket whose CHANGELOG line sits in an old version section (or is missing) is now released: tickets merged per git count as unreleased, stray lines move back to `## Unreleased`, a missing line is generated from the ticket title, and an identical repeated release failure is logged once (T-241)

## v0.4.3 (2026-12-12)

- T-237: dashboard Runs tab shows a multi-agent overhead panel (last 7 days, `GET /api/projects/<n>/overhead`, hidden without data); brain housekeeping appends one `Weekly overhead:` line to the brain Log every 7 days (no AI).

- The planner splits less (only independent parts or work over ~15 turns, never a small idea, prefers `then:` roles) and gives every new ticket a `split_reason`; koi keeps it in the child's front matter and in the `split` decision ("no reason given" when missing, never rejected).

## v0.4.2 (2026-12-12)

- T-236: `koi cost --overhead [--json]` and a section in `koi models` report multi-agent overhead without AI (stage tokens/cache share/turns, split vs unsplit, parallel overlap ignoring union-merge files like CHANGELOG.md, turns before first edit).

- `koi why T-N` (and Telegram `/why`) shows the latest decisions koi took for a ticket in plain words; `koi show` and `koi status` list the latest ones, and the dashboard has a Decisions panel, a ticket-drawer section and `GET /api/decisions`.

## v0.4.1 (2026-12-12)

- T-232: queue order is now bug fixes first, then priority (1 before 5), then closer to done (later stage), then fewer overlapping `touches`, then ticket number; this reverses the T-132 rule that put later stages before priority for non-bug tickets.

- Decision records: the engine writes one structured record (kind, choice, plain-words reason, small JSON data) to a new `decisions` table in `state.db` for each start, model choice, split, pacing hold, merge, resolver, release, retry and needs-human decision (old databases get the table on open; display comes later).

## v0.4.0 (2026-12-12)

- Add `koi.issues.providers`: stdlib REST layer to create, update, close, find and list issues on GitHub (incl. Enterprise), Gitea/Forgejo and GitLab behind one `Provider` interface, with `detect` for git remotes and retryable/non-retryable errors (not wired into the engine yet).

## v0.3.12 (2026-12-12)
- Per-tool budgets and doctor checks (T-098): the `/usage` gate applies to Claude only; API-billed tools (codex) use API-style caps on their own cost plus optional `tool_limits: {codex: {runs_per_day: N}}`; `koi doctor` checks each non-Claude tool's binary, credential variable (name only) and billing.

## v0.3.11 (2026-12-12)
- T-221: 'Agents in the pond' and `koi status` show one muted line when koi runs fewer agents than max_parallel (why, numbers, back-to-full time, Settings link); `/api/overview` adds `gate_info` and `gate_line`.

## v0.3.10 (2026-12-12)
- The uiux and tester role prompts check UI changes with `koi-shot` (desktop 1280x800 and phone 390x844, the ticket's locales, PNGs in `out/shots/`); the reviewer looks at those screenshots and the planner no longer plans "no browser" human actions ([T-185]).
- state.json now has a structured `gate_info` (`kind`, `allowed`, `max`, `message`, `resume_at`, `setting`) saying in plain words why koi runs fewer agents, also when paused or at full speed; `gate` is unchanged ([T-220]).

## v0.3.9 (2026-12-11)
- `billing.pace: even` now paces the 7-day week as well as the 5-hour session (new `pace_margin_week`, default 0.1; `pace` also accepts `session` and `week`); a window that is on pace is no longer slowed by the fixed slow-down line (`slow_band` below the stop line, 50% by default), and the gate text names the limiting window ([T-209]).

## v0.3.8 (2026-12-11)
- The agent image gets headless Chromium and a `koi-shot` helper (screenshot or text of a local page); `koi image build --no-browser` skips it; `koi doctor` has a non-required `browser` check ([T-183]).

## v0.3.7 (2026-12-11)
- `koi doctor` tells apart a failed `/usage` read, a `/usage` text it does not understand and a window with an unknown reset time (the last two are non-blocking, the reset case paces on the safe lane) ([T-219]).

## v0.3.6 (2026-12-11)
- Usage windows without a reset time show "reset time unknown" in `koi usage`, `koi status` (a `usage:` line), the budget gate reason, `koi doctor` and the dashboard meter, instead of hiding it ([T-218]).

## v0.3.5 (2026-12-11)
- `pace: even` with a session % but no reset time now runs 1 agent instead of bursting, and koi logs one `usage_timing` event (also for timing that contradicts the window span); `pace: burst` unchanged ([T-217]).

## v0.3.4 (2026-12-11)
- `/usage` parser reads reset times after extra `·` segments (`4h 23m of 5h`, `day 3 of 7`) in any order; `Window` gains `span_s`, `span_part_s`, `day`; new `usage.fetch_raw` ([T-216]).
- Conflict rule commands and the in-flight branch refresh (`integrate_early`, also once after each start) run on the background pool: the loop no longer freezes on them; `integrate_early(wait=False)`, `refresh:<id>`/`rules:<id>` jobs, stale `integrate-*` dirs removed at start ([T-214]).

## v0.3.3 (2026-12-11)
- Merge and hotfix verify (`git.verify_command`) run in the background, one merge at a time: the loop no longer freezes while tests run; `Engine.poll_background()` finishes the merge in a later tick, `state.json` projects get a `background` list, shutdown cancels it and the merge restarts later ([T-213]).
- T-208: the engine honours `git.commit_identity`: in `human-author` mode (default) the requester (or the repo's git user) authors agent, merge, hotfix and release commits with koi as co-author; `koi-author` keeps koi as author with requester trailers; `off` adds no credit at all (the setting was ignored before, so requester trailers used to be added always); with no git identity koi stays the author ([T-206]).

## v0.3.2 (2026-12-11)
- Add the background pool for non-AI commands (`koi.background.BackgroundPool`, runner `stop_command`, `limits.max_background`, default 2); not used by the engine yet ([T-212]).
- T-207: `git.commit_identity` setting (`human-author`/`koi-author`/`off`), `coauthor.commit_identity` helpers and an `author` option in `gitops.prepare_workspace`/merge helpers; engine wiring follows.

## v0.3.1 (2026-12-11)
- Dashboard no longer says "not running" while koi is busy in a long step (merge verify, updating branches): the supervisor refreshes `state.json` every 15 s from a heartbeat thread and records what it is doing (`supervisor.activity`); a stale file with a live pid shows `running · busy: <activity>` (T-187).
- Brain: `brain.settle` / `ops.settle_brain` settle pending notes of done-via-parts or dropped tickets without overwriting newer live notes ([T-203]).
- Engine settles brain-pending notes of closed split parents and of done or dropped tickets each loop; `koi doctor` warns about leftovers ([T-204]).

## v0.3.0 (2026-12-11)
- New `docs/executors.md` (how to write an executor adapter, with `codex` as the template) and `tests/test_executor_codex.py` (T-097).

## v0.2.5 (2026-12-11)
- T-195: dashboard MCP tab: list, add/edit form (secrets write-only), enable switch, per-stage assignment with allow/deny tools and a confirm for writes-outside-repo servers, remove, project selector, phone layout.

## v0.2.4 (2026-12-11)
- Container runtimes for stdio MCP servers: `uvx` in the agent image, `runner.image` validated and documented with an example Dockerfile, `koi doctor` warns when a stdio server's command is missing (docker image or PATH) and notes http/sse network needs (T-196).

## v0.2.3 (2026-12-11)
- Dashboard "Test sweeps" panel and `GET /api/sweeps`: latest sweep per branch, flaky tests, duration trend (T-169).
- T-194: dashboard MCP API: `GET/POST /api/mcp`, `PUT/DELETE /api/mcp/<name>`, `POST /api/mcp/<name>/enable|disable`, `PUT /api/mcp/assign`; secrets write-only, writes-outside-repo approval gate (`approve: true`).
- T-191: agent runs get exactly the MCP servers their workflow stage allows (`ctx/mcp.json` + `--mcp-config` for Claude, `-c mcp_servers.*` for Codex, secret names only, prompt notice); unsupported tools fail clearly.
- T-193: `koi mcp import` offers servers from `.mcp.json`, `~/.claude.json`, `~/.claude/settings.json` and `~/.codex/config.toml`; only picked ones are copied, disabled and unassigned, secret values only after confirmation.

## v0.2.2 (2026-12-11)
- T-192: `koi mcp list|add|edit|remove|enable|disable|assign` manages the MCP server registry (machine-wide or `-p NAME`), keeps secret values in the .env files (mode 600) and gates writes-outside-repo servers behind a person's approval per stage.
- Dashboard Settings: origin badges (project / machine-wide / built-in default), "override for this project" and "use machine-wide value", machine-wide page lists project defaults and which projects override them (T-136).

- Add `koi jobs list|run NAME` and a dashboard Maintenance tab (last/next run, result, Run now) for idle jobs (T-166).

## v0.2.1 (2026-12-11)
- MCP registry module `koi.mcp`: `mcp.servers` setting (machine-wide + per project), per-stage `mcp:` in workflows, `${NAME}`-only `--mcp-config` generation and `mcp__server__tool` rules; not wired into runs yet (T-190).
- Fix: `koi release` run while koi is up now asks the running supervisor to self-update (new `self_update` request): it restarts on the new tag and the dashboard container is rebuilt; prints `koi will restart on vX.Y.Z in a few seconds` (T-137).

## v0.2.0 (2026-12-11)
- Fix: review/testing tickets whose branch conflicts are left to the merge-time resolver when it is on; conflicts caused only by the base moving again are not counted toward `max_conflict_retries` (capped at 3x); notes say "rebase onto <work branch>" (T-186).
- Dashboard phone access: header `LAN: on` badge, Settings "Phone access" card (switch, pairing code with a browser-drawn QR and countdown, paired phones with Revoke), mobile `/pair` page and phone layout under 700px (T-163).
- Settings `fallback_tool`, `fallback_stages`, `fallback_max_complexity` and pure `koi.fallback.choose` (never for sensitive tickets or command stages); the engine does not use them yet (T-176).
- Engine and supervisor run eligible stages on `fallback_tool` while the usage gate is closed (new `runs.fallback` column, event "stage X on <tool> (fallback: Claude paused)", excluded from Claude's model learning); off by default (T-177).
- Settings `fallback_tool`, `fallback_stages`, `fallback_max_complexity` and pure `koi.fallback.choose` (never for sensitive tickets or command stages); see T-177.
- New `codex` executor (OpenAI Codex CLI, `tool: codex`; local models via your own Codex provider config), tokens recorded, cost 0.0 (T-175).
- A workflow stage with `tool: human` is shorthand for `kind: human`: no run starts, the ticket waits in its column until a person moves it; `koi workflow show` lists it as human (T-096).
- Digest is pushed when koi pauses for usage and daily after 08:00 when something happened; `/digest` in Telegram; dashboard card while paused (T-174).
- Brain housekeeping without AI while paused and after merges (fix map rows, refresh `skeleton/`, write `brain-attention.md`; throttled, never raises); runs get `ctx/skeleton/` for the ticket's `brain_areas`; new `brain.skeleton` setting and `koi brain maintain` (T-172).
- `koi dash --lan` / `--no-lan`, `koi dash pair|devices|revoke`: opt-in dashboard on private LAN addresses (plain HTTP, device pairing), `koi.lan` container label recreates the container on change, `koi doctor` warns while on, README "Use koi from your phone" (T-162).
- `koi config get --show-origin`, `set/unset --global | --project NAME`, ORIGIN column in `koi config list`; README "How settings are resolved" (T-135).
- `koi digest [--mark]` and `koi.digest`: AI-free plain-text digest of merges, cost, open human actions, resume time, next tickets and week-usage forecast (T-173).
- New pure `koi.skeleton` module: per-area outlines of Python/JS/TS source (`outline_python`, `outline_js`, `build`, `refresh` rewriting only areas whose `source_hash` changed); not wired into runs yet (T-171).
- T-134: settings API: project keys can be written machine-wide (`global_default` scope, `defaults:` in koi.yaml), `settings.resolve`/`overrides` report where a value comes from; new `max_agents_total`; `max_parallel` is replaced by `billing.max_parallel` and migrated on the next koi.yaml write.
- Dashboard: optional authenticated LAN listener (`KOI_LAN_PORT`, `KOI_LAN_HOSTS`): exact Host allow-list, device pairing cookie, per-IP pairing rate limit; `/api/devices*` and `/api/lan` endpoints (T-161).
- Test sweeps while paused (`sweep.enabled`, `sweep.reruns`, `sweep.interval_h`, off by default): the tips of the work and release branches are tested without AI; failures not yet in an open ticket become one bug ticket (deduped per test by `sweep-id:`), a new commit is swept right away, flaky tests one "Stabilize flaky tests" ticket (T-168).
- Hotfix lane: tickets with `hotfix: true` (`koi new --hotfix`, planner) branch from the release branch, merge there, get their own patch release and tag, and the release branch is merged back into the work branch; a merge-back conflict becomes a human action (T-124).
- Idle jobs runner (`koi.jobs`): registry of free jobs with `paused`/`idle`/`every` triggers and a time limit, one at a time per project and never beside an agent run, results as `job` events; settings `jobs.enabled` (machine default, project override) and `jobs.disabled`; run by the supervisor and engine tick; ships a `selfcheck` job (T-165).
- `koi.brainmaint`: AI-free brain checks (missing paths, broken links, oversize notes, unlisted source files) and an idempotent fix that appends unlisted files to an `## Unlisted files` section; `attention` lines for the rest (T-170).
- Dashboard labels costs of subscription projects "API-equivalent (included in your plan)"; project summaries expose `billing_mode`; API projects unchanged (T-115).
- T-159: new settings `dashboard_lan`, `dashboard_lan_bind`, `dashboard_lan_hostname`, `dashboard_device_days` and `koi.lan` (private-address detection, allowed Host names); nothing listens on the LAN yet.
- Dashboard run drawer shows the run's `out/shots/` screenshots as thumbnails (`GET /api/projects/<n>/runs/<id>/shots` and `/shots/<file>`) (T-184).
- Idle git upkeep, no AI (for the idle-jobs runner, T-145): new `koi.gitclean` and `Engine.refresh_inflight()` (fetch, then merge the work branch into in-flight ticket branches; conflicts only flagged) and `Engine.git_cleanup()` (delete merged `koi/T-*` branches locally and on the remote, prune remote refs/worktrees, remove stale scratch checkouts, `git gc --auto`); not scheduled yet (T-146).

- Release notes mark partly finished ideas ("part 2 of 3 of T-138") (T-182)
- New release rules: a finished feature (standalone ticket, or the last child of a parent) triggers a release; open parents and siblings never block it; only an incomplete `ships_with` group waits. New `git.release_debounce_minutes` (default 10) lets a burst of merges ship once; reasons name the rule (feature / release_every / idle / hotfix) (T-181).
- New pure `koi.sweep` module (run a test command, rerun failures to split failing from flaky, `fingerprint` for dedupe) and a `sweeps` table in the store with `add_sweep`/`recent_sweeps`; not wired into the engine yet (T-167).
- `koi show T-N` prints `requested by: Name <email>` and the dashboard ticket detail returns `requested_by` (only when set); the drawer shows the name with the email as a tooltip (T-142).
- Dependencies tab hides done tickets (toggle) and explains the critical path in plain words; Models tab hides unjudged rows (toggle), explains "judged", and shows the minimum judged runs needed, also as `min_samples` in `/api/projects/<n>/models` (T-117).
- Settings tab: human labels with the key in small text, billing-mode-aware fields (other mode's fields hidden, "Show all" toggle) and a read-only Machine-wide section on project pages; the settings API adds `label`, `applies_to`, `billing_mode`, `machine` (T-116).
- Board cards show one role tag (`role · model` while running, else the column's next role, computed in `server.role_tag`); narrower columns, Done collapsed to a "Show latest" link and a scroll shadow so Merging and Done fit at 1280 px (T-114).
- New `koi.devices` store for web device pairing: one-time pairing codes, hashed device tokens (mode 600 `state/devices.json`), revoke, and a pairing rate limiter; no HTTP yet (T-160).
- Hotfix lane building blocks (not used by the engine yet): `Ticket.hotfix`, `release.next_patch`, `gitops.branch_base`/`merge_hotfix`/`merge_back` (T-123).
- Agent prompts tell every role to report outside-the-repo steps as `human_actions` (with `setting` for a koi settings change) instead of burying them in handoff.md; the planner plans such steps as human actions with `- [ ] Human:` acceptance criteria (T-107).
- The merge-conflict resolver's `human_actions` are stored on the ticket like every other role's; before, they were dropped (T-107).

## v0.1.3 (2026-12-10)
- Release tab shows the real last tag with its date (newest `v*` tag reachable from the work branch; never `null`), since when a release is blocked by an idea's open tickets (`blocked_since`), and the new `git.release_max_wait_days` (default 3, 0 = never) releases the finished work after that wait (T-112).
- A usage/budget pause (`paused_until`) now stops only AI stages: `tool: command` stages, merges, `verify_command`, releases and issue sync keep running; a human pause (`paused`) still stops all new runs (T-164).
- Split tickets inherit the parent's priority; a child's own `priority` is used only with a `priority_reason` in its file (the reason is logged on the ticket) (T-118).
- Every commit koi makes for a ticket (agent, leftovers, merge, conflict resolution, release) gets a `Co-authored-by` trailer for the requester (or `git.co_author`); koi stays author and committer (T-141).
- Tickets record `requested_by: "Name <email>"` (from git `user.name`/`user.email` when created via CLI, dashboard, Telegram or new project; children inherit it) and the new `git.co_author` setting (`Name <email>` or `off`) with a `koi.coauthor` trailer helper; commits do not use it yet (T-140).

## v0.1.2 (2026-12-10)
- The scheduler starts tickets further along the workflow first (review before in_progress, testing before review, and so on), then by priority; backlog and planned tickets stay priority-ordered, bugs still go first (T-132).

## v0.1.2 (2026-12-10)
- A split ticket gets the new status `split` instead of `done` and becomes `done` only when all its children are done or dropped; `koi status`, the board and the drawer show `split → T-1, T-2 (1 of 2 done)` (`split_summary` in the ticket JSON) (T-131).
- Bug tickets (`kind: bug`) are scheduled before features of any priority and trigger an automatic release right after they merge, even with other tickets open; a bug whose `ships_with` partner is unmerged still waits (T-130).
- Ticket **kind** (`feature | bug | chore`) in front matter: `koi idea --bug` (and `goal`), the dashboard's "bug / hotfix" checkbox and **Mark as bug** button (`POST /api/projects/{p}/tickets/{id}/kind`), and the planner's classification (`kind` in result.json and in new tickets); missing kind reads as feature, a human's bug is never downgraded (T-129). The "bug / hotfix" checkbox also applies when the idea creates a new project.

- Layered config: `defaults:` in `config/koi.yaml` (same shape as a project yaml) sits under each project's values (project > machine default > built-in); the old top-level `max_parallel` now only means the default `billing.max_parallel` per project, and the new optional `max_agents_total` is the cap across projects (none by default) (T-133).
- Dashboard shows one time format from the browser locale (`Intl`: 24h for es-ES, 12h for en-US): absolute times everywhere, and feeds (events, agents, runs, history) use relative times such as "5 min. ago" with the absolute time on hover (T-113).

## v0.1.1 (2026-12-10)

- Release the work branch at once when the project has no open tickets (also when only `needs_human` tickets older than the new `git.release_idle_blocked_hours` remain); no model call, ignores `release_every` and open parents (T-128).
- Ticket detail no longer fails with a 500 when the dashboard cannot see the project's repo (Docker mounts only `~/.koi`): the ticket still loads, shared-file hints fall back to plain string overlap, and any part that cannot be read is listed in a new `warnings` field and shown in the drawer; every other GET endpoint is checked to work without the repo (T-122).
- Workflow tab: a kind legend, per-kind fields (Model and roles only for agent stages, no routing fields on Done), the merge stage's kind read-only with the hint "set by git.auto_merge in Settings", side lanes Needs you and Paused with counts and explanations, and a read-only Released step after Done when work and release branches differ. The board's fallback labels match `workflow.LANES` (Ready, not Planned) and "Pick up" wording is gone (T-111).
- One column-name system: `workflow.LANES` (Ideas, Ready, Building, Review, Testing, Merging, Done; side lanes Needs you, Paused) names stages in the board API, workflow API, `koi status`, `koi workflow show` (new LABEL column) and default stage titles; stage ids are unchanged. `GET /api/projects/{p}/workflow` now returns per-stage `label`/`description`, shows Merging as automatic or human from `git.auto_merge`, drops model/roles from automatic/human stages, and adds `side_lanes`, `legend` and `release` (display only; saving never stores the derived kind) (T-110).
- "Can't read your Claude usage" is sent only after 3 failed `/usage` reads in a row (not on the first one, e.g. right after a reboot), and a "usage readable again" notice follows the first successful read; koi runs 1 agent at a time meanwhile (T-119).
- **Apply** for settings-type human actions: an action with a `setting` {scope, name, key, value} can be written through the settings layer with one click (dashboard button "Apply key = value", `POST /api/actions/<ticket>/<id>/apply`) or `koi actions apply T-012 A1` (asks first, `--yes` skips) and is then resolved; unknown keys, invalid values, wrong scope, unknown project and secrets are refused and the action stays open; agents and the coordinator never apply (T-106).
- Dashboard **Needs you** panel at the top of the main page lists open human actions (blocking first, hidden when none): ticket link, what, why, how (monospace, copyable) and **Mark done**, which calls the new `POST /api/actions/<ticket>/<id>/resolve` (body `project`); agent text is shown as plain text (T-105).
- Workflow stages can run a shell command with no AI (`tool: command`, `command: "..."`): exit 0 passes, else `on_fail`; zero cost, no budget gate (T-095).
- `tool:` project key (default `claude`) and a stage `tool:` in `workflow:` pick the executor per stage; unknown names fail the config load or the stage check, and a run that cannot start with its tool sends the ticket to needs_human (T-094).
- `human_actions` in an agent's `result.json` (`what`, `why`, `how`, `blocking`, optional `setting`) are stored on the ticket, notified once and listed under "Needs you" in `koi status`, in `GET /api/actions` and in each ticket's JSON; an open blocking one sends the ticket to `needs_human` instead of `done` until `koi actions resolve <ticket> <id>` (T-104).
- Dashboard **Workflow** tab: add/remove/reorder stages, pick roles, load presets, and edit role prompts with markdown preview, diff against the built-in and reset (`/api/projects/{p}/workflow`, `/roles`; POST or PUT with the page token). `workflow:` blocks are now written with indented lists so later edits keep working.
- Executor interface (`src/koi/executors/`): the command inside `ctx/run.sh` and the usage parsing now live behind an `Executor` (`RunSpec.tool`, `runs.tool`); only `claude` exists and `run.sh` is byte-identical (T-093).
- `koi workflow show|edit|preset NAME` manage the project pipeline; an invalid workflow is never written, and removing a stage that holds tickets needs `--move-to STAGE` (tickets are moved, never deleted; refused while the engine runs one) (T-091).
- The engine runs tickets through the configured `workflow:` (dispatch statuses, roles, `on_pass`/`on_fail`, human stages, `max_loops` giving needs_human); the default workflow behaves exactly as before (T-090).
- Board statuses, `koi move`, the `koi status` icons and the dashboard columns/counts follow the project's workflow: a ticket whose status is one of its custom stage ids loads and gets its own column; unknown statuses are still rejected; the default workflow looks the same (T-089).
- Per-project agent role prompts: `projects/<n>/roles/NAME.md` overrides a built-in role or adds a custom one (several roles can be combined into one system prompt); `koi role list|edit|diff|reset` manages them; new built-in `security` reviewer prompt (not scheduled by the engine yet) (T-088).

## v0.1.0 (2026-12-10)
- New `src/koi/workflow.py` and a `workflow:` project config key: the pipeline as validated data with presets `standard`, `solo`, `strict`, `docs-only`; parsed only, the engine behaves as before (T-087).

## v0.1.0 (2026-12-10)
- `koi cost` adds a cost-per-ticket table (highest first, with run counts) and the 5 most expensive runs with run id, ticket, role, model, turns and cached tokens; older runs without turns or cache show `-` (T-085).
- A running `koi up` reloads a project's `koi.yaml` when its file changes (models, routing, billing, limits, roles apply to the next run); an invalid file keeps the old settings and notifies once; repo, secrets and `runner.kind` still need a restart (T-084).
- Dashboard "Add an existing repository" shows what koi detected for the path (`POST /api/detect`) and lets you edit name, branches, test command and runner before adding (T-078).
- New `koi models [--role R] [--json]` and a dashboard Models tab (`/api/projects/<n>/models`): learned model scores, what koi would pick now and why; each run shows its model reason in `koi show` and the dashboard (T-076).
- Show merge conflict resolutions and their cost: `koi cost` section "Merge conflicts" by kind (none/auto/resolver/programmer), resolutions and a totals line in `koi status`, and a "Merge conflicts" list in the dashboard ticket drawer; clean merges record a `merge` event (T-070).
- Reviewer marks blocking findings `blocking_kind: code|docs` (missing = code); docs-only bounces are stored as `docs_bounces` and never escalate the programmer above medium (T-081).
- New `billing.pace` (`even` default | `burst`): on a subscription, usage is spread over the 5-hour session window (full speed when behind, 1 agent when slightly ahead, wait when far ahead); `burst` keeps the old behaviour (T-083).
- Shorter agent runs: the user prompt states the turn budget and an 80% commit-and-hand-off rule, role prompts add lean reading rules, and a coding run that hits `max_turns` with commits and a handoff is continued in a fresh run (max 2 per stage, not a failed attempt) (T-082).
- Learn model quality per (role, complexity, risk) from run history and pick the cheapest good-enough model (`models.learning`); runs record `model_reason` and a quality judgement (T-075).
- Automatic releases decide after each merge with rules (half-done ideas and docs-only sets wait, `git.release_every` default 5, finished ideas release), ask the small model when unsure (`git.release_ask_model`), record each decision as a `release_check` event and show it in the dashboard Release tab (T-074).
- Dashboard **Settings** tab: edit machine-wide and per-project settings (grouped, with help, validation errors per field, reset to default, write-only secrets, restart banner) via new `/api/settings` and `/api/projects/<n>/settings`, using the `koi config` writer (T-072).
- Releases (with a separate work branch) are one `--no-ff` merge commit `Release vX.Y.Z` on the release branch with the changelog notes as message, tagged, and the work branch is moved to the same commit so consecutive releases never conflict; new projects default to `work_branch: koi/dev` (existing configs unchanged) (T-073).
- Cheap model defaults: programmer/uiux large tickets start on the medium model, new `models.escalate_after` (default 2) sets failures per tier step, default `max_turns` lowered (programmer/uiux 30, reviewer/tester 15); `koi doctor` flags redundant routing overrides (T-080).
- Planner rule: coding tickets (programmer, uiux) are never `large`; the planner splits work into small or medium tickets of about 15 agent turns (one module plus its tests), and koi stores a `large` coding ticket as `medium` (T-086).
- New `koi config` (get/set/unset/list/edit/path and an interactive menu) backed by one settings schema (`src/koi/settings.py`) and a comment-preserving YAML/.env editor (`src/koi/yamledit.py`): changes are validated (the file must still load), backed up to `state/config-backups/` (newest 20), written atomically, `.env` files mode 600, secrets never printed; README settings table generated by `python3 -m koi.settings --markdown` (T-071).
- Add cheap merge-conflict resolution at auto-merge time: plain git, then automatic rules (union files, lockfiles regenerated by their tool, new `git.conflict_rules` for generated files), then a small `resolver` agent (haiku, one tier up on a second try) that sees only the conflict hunks and both tickets' goals; nothing is pushed unless `verify_command` passes; only then does the ticket go back to the programmer (not a bounce). Changes outside the hunks set `resolution_extra` and leave a `Resolution diff` handoff. Switch: `limits.conflict_resolver` (T-069).
- `koi init` / `koi project add` detect your setup (test command from CI/Makefile/package.json/…, git host, `dev`/`develop` work branch, rules files, AI CLIs, Docker) and reuse it; no Docker suggests the local runner; agent prompts point to AGENTS.md/CONTRIBUTING.md/CLAUDE.md when present; new `src/koi/detect.py` (T-077).
- Brain: `Decisions.md` and `Log.md` are append-only (`brain.append_only`): agents write only their new lines and koi appends them without duplicates; an empty note or `<Note>.md.delete` in `out/brain/` un-stages it (`brain_unstaged`); runs get the last 20 lines of Decisions in `ctx/brain/Decisions (tail).md` (T-064).
- One unreadable ticket file no longer breaks the board or reuses its ID: new IDs come from file names, `handoffs/` folders and a `.next_id` counter (never from headers); broken tickets are listed in `koi status` and the dashboard (banner with file, line, YAML error and fix hint), skipped by the engine with one notification, and failed by `koi doctor`; dashboard 500s now show the exception (T-066).
- History tab works in the Docker dashboard: the supervisor writes `state/projects/<p>/history.json` (commits, tags, branches, ahead/behind, commit details) when refs change; the dashboard serves it when the repo is not visible, shows "updated Xs ago" or "start koi to see live history" (T-063).
- Add integrate early: after each merge koi merges the work branch into every other in-flight ticket branch (never rebased or forced; branches with a running agent wait for the run to end; conflicts leave the branch unchanged and set `conflict_with_base`); turn off with `git.integrate_early: false` (T-068).
- Layout migration now also moves per-project `brain/`, `brain-pending/` and any other unknown project folder to `projects/<n>/`, moves a yaml-less folder holding only brain dirs to `projects/<n>/brain`, and is no longer blocked by `state.json`/`koi.pid`/`koi.log` a new koi already wrote (old log kept as `koi.log.pre-migration`); `koi doctor` lists unknown items in `~/.koi` with a fix (T-052).
- `touches` no longer blocks starting a ticket: non-overlapping tickets go first within a priority, and at most `limits.max_same_file` (default 3) in-flight tickets may share a file; CHANGELOG.md never counts. Priority 1/2 ideas skip the `plan_ahead` queue. `koi show` and the drawer say "shares … with T-x (will merge)" (T-067).
- Self-update: before restarting on merged koi code, the supervisor runs the new code read-only against the real `~/.koi` (hidden `koi smoke`, JSON per project) and restarts only if every running project still loads; otherwise it notifies once per update and keeps the old code running (T-061).
- New `ships_with: [T-x]` ticket field: tickets that are only safe together merge as one group once all are ready to merge (one scratch checkout, merged in order, one verify, one push; a conflict or failing check pushes nothing); the planner writes it when splitting, and planner, reviewer and tester prompts now require backward compatibility with existing user data (T-062).
- Dashboard top bar shows the disk usage of `~/.koi` next to the usage meters, refreshed at most every 10 minutes (`overview` gains `disk`) (T-049).
- Tests pin the dashboard tab switcher hiding the kanban board under Runs and Project summary (T-048); no behaviour change.
- Dashboard: new History tab lists the project's latest commits live (new ones flash) with a commit drawer; API gains `/history` and `/commits/<sha>`, `gitops.log`/`show` (T-047).
- Dashboard: new Dependencies tab shows ticket dependencies by level with the critical path highlighted and an effort total; project API gains `deps` (`koi/depgraph.py`) (T-046).
- Dashboard board: each column is sorted by priority (1 most urgent first, then ticket number; Done stays newest first), and the ticket drawer shows the `P<n>` priority tag next to the cost (T-045).
- CLI usage errors explain what can be done: after argparse's usage and error lines, the choices of the argument with one line each (`koi service`, `project`, `image`, `move` status, `cost` period), the command list for an unknown command, and `More: koi <command> -h`; an unknown ticket suggests `koi status -a`. Exit codes unchanged (T-050).
- Dashboard: after a restart the open tab re-reads its token and retries a rejected action once, so no manual reload is needed; the 403 message no longer says "reload the page" (T-044).
- Dashboard: opening a ticket that waits for a human shows a "Needs your decision" panel (reason, questions, answer box, Send answer & continue); the answer is sent as a retry note; ticket detail API gains `blocked` (T-043).
- Brain updates are expected on every code ticket: programmer/uiux prompts require updating area notes (or `Brain: unchanged because ...`), the reviewer requests changes without one, notes need a `[[wikilink]]`, and koi logs `brain_not_updated` / `brain_warning` (broken links, notes near the size limit) without ever blocking (T-040).
- First start of the new version migrates an old flat `~/.koi` to `config/ projects/ state/` safely and once (`koi/migrate.py`: refuses while koi or an agent run is alive, runs left `running` by a crashed koi are reconciled instead of blocking, backup tarball, shared `secrets.env`, run paths rewritten); `~/.koi/README.md` explains the tree; `koi doctor` flags old-layout leftovers and `koi down` can stop an old-layout koi; neither migrates (T-034).
- New `~/.koi` layout from one module (`koi/paths.py`): `config/` (`koi.yaml`, shared `secrets.env`, `projects/<n>.yaml` and `<n>.env`), `projects/<n>/board/`, `state/` (`koi.db`, `state.json`, `koi.pid`, `install.json`, `requests/`, `logs/koi.log`, `projects/<n>/koi.db` and `runs/`); secrets precedence is environment, then the project `.env`, then `secrets.env`; new projects no longer copy tokens. Existing `~/.koi/<project>/` data is not moved yet (a follow-up migrates it) (T-033).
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
