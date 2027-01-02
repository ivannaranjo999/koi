# Changelog

## Unreleased

## v1.1.1 (2027-01-02)

- Fix: `runner.cpus`, `runner.memory`, `runner.image`, `billing.mode`, `project.enabled` and `git.work_branch` now apply to a running koi without a restart (T-713).
- Agents and test containers are told their CPU limit, so `pytest -n auto`, `nproc` and build tools no longer start one process per core of the computer ([docs](docs/settings.md#cpu-and-memory-of-agents)) (T-713).

## v1.1.0 (2027-01-02)

- New setting `git.version_scheme`: `semantic` (default, changelog words) or `linux` (a feature raises the second number, fixes and chores the third, only `--version` the first) ([docs](docs/merging.md#version-numbers)) (T-712).
- Docs: shorter README and design page, getting started split into short pages, and a new docs index.
- `CHANGELOG.md` has one short line per change, so old versions are quick to read (T-690).
- kAI proposes the project's own tools at setup (a program the repository needs that the agent image lacks, such as Godot, Flutter or LaTeX), with exact steps, and asks before `koi set project-tool`; the build still waits for your yes in Needs you ([docs](docs/kai.md#your-projects-own-tools)) (T-669).

## v1.0.0 (2027-01-02)

## v1.0.0 (2027-01-02)
- Old `CHANGELOG.md` versions you shorten now stay in place at release (T-689).
- `koi describe release` is gone (`koi get release --decisions`); `koi get role` is a card, `--prompt` prints the prompt, `describe role` shows both.
- BREAKING: `koi describe cost` is now `koi get cost --overhead`; new default period `all`; days and months (also spending caps) start at local midnight (T-687).
- `koi describe usage` is gone: `koi get usage` says why koi is paused or slowed (T-686).
- Agents can ask for a missing tool; one yes declares and builds it (T-668).

## v0.14.44 (2027-01-02)
- New `koi delete project NAME`: data is kept (`--restore`) unless `--purge` (T-680).

## v0.14.43 (2027-01-02)
- Change a ticket's text later: `koi set T-3 note="..."`, `--from -` or `koi edit ticket T-3`.

## v0.14.42 (2027-01-02)
- `billing.reserve_for_me` and `billing.pace` now count for the whole computer only; if a project file kept less than 30%, set it again with `koi set config billing.reserve_for_me VALUE` (T-685).

## v0.14.41 (2027-01-02)
- `koi get cost` shows tokens read from the project brain and code per role (T-684).
- Agents read the project brain through a short index and use fewer tokens (T-682).

## v0.14.40 (2027-01-02)
- Brain upkeep removes deleted files from notes and reports lost notes in one ticket (T-683).

## v0.14.39 (2027-01-02)
- `risk: sensitive` now means harm that undoing the code does not repair, and needs a `risk_reason` (T-670).
- Agents get every area note of the project brain.

## v0.14.38 (2027-01-01)
- Project tools: declare them with `koi set project-tool`, approve in Needs you, and koi builds them into the project's image (T-663, T-667).
- Project tools that are not public can use your own files and secrets (`files=`, `secrets=`) (T-665).
- `docs/settings.md` is half as long; MCP servers and project tools have their own pages (T-629).

## v0.14.37 (2027-01-01)
- Calmer Pond koi and one look for all lists (T-653, T-618).
- `koi run image --for-project` builds the declared project tools (T-664).
- 9 settings are gone, 1 merged; `home_max_gb` is gone (`~/.koi` has no size limit) only 7 daily backups are kept, and to turn backups off put `backup` in `jobs.disabled` (T-628).
- 12 more settings are gone, 1 merged; a test file may now be twice `code.max_file_lines`.

## v0.14.36 (2027-01-01)
- 9 settings are gone: `fallback_tool` now covers all stages for small tickets, and old `rw` mounts without `mounts_rw: true` become read-only (T-626).
- Tickets with work that get an answer, retry or resume show in Building (T-658).

## v0.14.35 (2027-01-01)
- The `models.routing`, `effort`, `learning` and escalation settings are gone; use `models.quality_bias` or `roles.<role>.model` (T-625).
- The usage table shows when koi starts again (T-652).
- Pond and Summary show work without AI (T-619).

## v0.14.34 (2027-01-01)
- Ten `git` settings are gone; `git.co_author: off` now also makes koi the author of every commit (T-624).
- The kAI panel no longer shows a "starting kAI" pop-up over the terminal (T-651).

## v0.14.33 (2026-12-31)
- An open dashboard tab reloads by itself after koi updates (T-650).

## v0.14.32 (2026-12-31)
- One status button in the top bar; usage bars are in the Speed box (T-631).

## v0.14.31 (2026-12-31)
- Agents run only the tests related to their change, which is faster (T-662).

## v0.14.30 (2026-12-31)
- Outside contributors agree to a contributor agreement once (T-657).
- The usage pause sentence and resume time follow the newest reading (T-659).
- Existing projects get no `koi/dev` branch or releases: tickets end as a pull request or ready branch (T-639).

## v0.14.29 (2026-12-31)
- koi is now licensed under AGPL-3.0-only; up to 0.14.28 stays Apache-2.0 (T-656).

## v0.14.28 (2026-12-31)
- Clearer Pond, buttons and Summary on the dashboard (T-595, T-594).
- Fixed: the board no longer has a shadow over its last column (T-649).
- `roles.<role>.max_parallel` and `max_turns` are gone; only `billing.max_parallel` and `max_agents_total` limit agents.
- koi finds the language versions your project needs and, after your yes, builds them into its image (T-640, T-641).
- In existing projects, tests that already fail no longer block merges, releases or hotfixes (T-637, T-638).

## v0.14.27 (2026-12-31)
- While usage is ahead of pace, your tickets go first (T-646).
- In existing projects agents make the smallest change (T-635).

## v0.14.26 (2026-12-31)
- The default of `models.quality_bias` is now `balanced`; for the old one run `koi config set models.quality_bias quality` (T-648).
- Fixed: old Latin-1 or CRLF files keep every byte (T-636).

## v0.14.25 (2026-12-30)
- Fixed: a virtualenv in your repository no longer makes it count as koi's own (T-643).
- Setup recognises an existing project and changes only what is needed (T-634).

## v0.14.24 (2026-12-30)
- Fixed: the project brain keeps sub-notes that are still linked (T-583).

## v0.14.23 (2026-12-30)
- The Pond's koi come in 13 colours (T-593).

## v0.14.22 (2026-12-30)
- The brain's list of undescribed files shrinks by itself (T-579).
- Fixed: a weekly reset with a year in it is read.
- 8 `limits` settings are gone; retry a ticket with no resolver runs left with `koi retry T-x --to in_progress`.

## v0.14.21 (2026-12-30)
- More settings are gone (`tick_seconds`, some `limits.*`) (T-621).
- One command style, `koi VERB THING`, replaces `koi config`, `workflow`, `role`, `rule`, `project`, `skill`, `mcp`, `release`, `dash`, `job`, `system`, `edit`, `drop`, `undrop` and `todo`; update your scripts (T-609 to T-612).
- `koi -h` fits one screen, and the command docs are shorter (T-613).

## v0.14.20 (2026-12-29)
- `koi get` and `koi describe` cover setup and reports; `ls`, `show`, `why` and other old reading commands are gone (T-607, T-608).
- Proof shows the pictures that matter (T-620).

## v0.14.19 (2026-12-29)
- Phones: no sideways scroll, and buttons large enough to tap (T-567).

## v0.14.18 (2026-12-29)
- Smoother Pond and the new look for dashboard dialogs (T-616, T-617).
- `koi` reads like `kubectl`: `koi get tickets`, `koi describe T-3`; `ls`, `show T-3` and `why T-3` are gone (T-606).

## v0.14.17 (2026-12-29)
- Fixed: merge tests could fail by chance.

## v0.14.16 (2026-12-29)
- Fixed: a Pond koi keeps its shape while it swims in (T-615).

## v0.14.15 (2026-12-29)
- Telegram support is gone; delete any old `telegram:` section and the bot token line in your `.env` files (T-605).
- New quieter look for Board, Dependencies and Queue (T-565).

## v0.14.14 (2026-12-28)
- After your OK, koi asks again only when something you can see may have changed (T-578).
- koi files a bug when a project's tests on GitHub keep failing; private repositories need `Actions: read` on `GITHUB_TOKEN` (T-591).

## v0.14.13 (2026-12-28)
- Agents can check clicks and animations with `koi-shot` film strips (T-590).
- Dashboard: no more grey bars or cut focus rings on press (T-589).
- Dashboard has three places: Pond, Summary and Board (T-564).

## v0.14.12 (2026-12-28)
- Fixed: kAI hides a recreated `.env` file again (T-592).

## v0.14.11 (2026-12-28)
- Pacing now aims at your stop line, so koi no longer uses up its share early and then waits (T-588).

## v0.14.10 (2026-12-28)
- Old command names are gone (`koi goal`, `queue`, `done`, …); update your scripts, and change `koi ci-check` in `commands.verify` to `koi system ci-check` (T-585).
- Old setting names (`git.verify_command`, `git.base_branch`, `billing.pace_margin_week`, top-level `max_parallel`) are now errors; rename them (T-586).

## v0.14.9 (2026-12-28)
- koi no longer copies its board to GitHub, GitLab or Gitea issues (T-570).
- A `~/.koi` in the layout from before 9 December 2026 is no longer moved (T-584).
- Cheaper builds: `models.quality_bias` `cost` and `balanced` use the medium model more, and `koi models` compares both (T-581, T-582).
- Small review findings are fixed on the medium model (T-580).

## v0.14.8 (2026-12-28)
- `lane.solo` settings are gone; in your own stage lists small tickets are now reviewed too (T-558).

## v0.14.7 (2026-12-27)
- New Pond page: one koi per running agent (T-563).

## v0.14.6 (2026-12-27)
- `koi skill add` takes a GitHub folder address, and `koi skill ls` shows who uses each skill (T-534, T-577).
- Agents get the variables of the test command, such as `PYTHONPATH` (T-572).
- The `programmer` role is gone; before you update, delete `models.effort.programmer`, `models.routing.programmer` and `programmer:` under `roles:` and `skills.roles`, and use `builder` in your own stages (T-556).
- The `planner` role is gone; before you update, delete `limits.plan_ahead`, `models.effort.planner`, `models.routing.planner` and unused `planner:` roles (T-555).
- Limited roles get fewer refused commands (T-569).
- The "Your OK" column hides when empty (T-576).

## v0.14.5 (2026-12-27)
- "Your OK" with `when: design` asks only about design work (T-575).
- Planner questions with ids (`Q1`) are gone (T-554).
- New look for the dashboard and pairing page.
- The `tester` role is gone; before you update, delete `limits.max_checks`, `git.check_command`, `git.check_timeout_min` and `models.effort.tester`.

## v0.14.4 (2026-12-27)
- koi removes the branches finished tickets leave behind (T-541).

## v0.14.3 (2026-12-27)
- kAI can add a "Your OK" step for design changes and change the workflow by chat (T-568, T-551).
- UI tickets get a design guide; `skills.design_guide: false` turns it off (T-560).
- Fixed: a Ready ticket waits for the tool of the `planned` stage (T-552).
- The `lean` workflow is now `default` without a `testing` stage; before you update, delete `workflow: lean` and any `testing` stage, and move tickets still in `testing` (T-549).
- koi ships no skill any more; remove `ui-ux-pro-max` from `skills:` (T-557).
- Presets `standard`, `solo`, `strict`, `docs-only` and the `security` role are gone; remove them from your config (T-550).

## v0.14.2 (2026-12-26)
- Fixed: new daily jobs are no longer reported as `never ran` (T-536).

## v0.14.1 (2026-12-26)
- While waiting for tokens koi refreshes the agent image; runs share package downloads (T-154).

## v0.14.0 (2026-12-26)
- New daily cleanup and backup jobs without AI (T-153).

## v0.13.15 (2026-12-26)
- Releases no longer wait for the next usage window (T-151).
- The dashboard has a Pond page with every running agent (T-526).
- koi warns when an agent may be stuck (T-523).
- Watch live shows test results, turns, changed files, CPU and memory, with Stop and Restart (T-522, T-525, T-524).

## v0.13.14 (2026-12-26)
- koi stays responsive while it tests a release.

## v0.13.13 (2026-12-26)
- You see where a ticket's time went (T-520).
- Fixed: pause and resume no longer moves a building ticket to Ideas (T-527).
- Quieter event log and no more unsolvable "split the brain note" tickets (T-359, T-447, T-448, T-449).

## v0.13.12 (2026-12-25)
- After a pacing pause koi works longer at a time (T-326).

## v0.13.11 (2026-12-25)
- Fixed: a session window not yet started no longer slows koi to 1 agent (T-301).

## v0.13.10 (2026-12-25)
- Fixed: secrets are hidden when koi copies a transcript to a ticket (T-284).

## v0.13.9 (2026-12-25)
- The board shows split ideas as groups with progress (T-198).

## v0.13.8 (2026-12-25)
- Ticket ids have no leading zeros (`T-7`); old ids still work (T-127).

## v0.13.7 (2026-12-25)
- Fixed: the board scrolls sideways over a column too (T-125).

## v0.13.6 (2026-12-25)
- Projects of equal priority share agent slots in turn (T-519).

## v0.13.5 (2026-12-25)
- Fixed: a release interrupted by a kill is finished or redone at the next start (T-518).

## v0.13.4 (2026-12-25)
- After a crash koi goes on with its runs instead of paying for them again (T-517).

## v0.13.3 (2026-12-25)
- Fixed: a running deploy or fetch is no longer reported as interrupted (T-521).

## v0.13.2 (2026-12-25)
- An AI service outage no longer counts as a failed attempt (T-516).

## v0.13.1 (2026-12-25)
- Status, usage and digest answer in short lines (T-492).

## v0.13.0 (2026-12-25)
- New agent tools: Gemini CLI and GitHub Copilot CLI (T-506, T-505).
- Lists and messages are shorter and fit the terminal (T-490, T-493, T-494).

## v0.12.12 (2026-12-24)
- `koi config ls` and `koi models` show only what matters (T-489).
- Old run folders are deleted after `runs.keep_days` (default 90); set `koi config set runs.keep_days 0` before updating to keep them (T-400).

## v0.12.11 (2026-12-24)
- A paired phone signs in again with a 6-digit code (T-296).
- `koi logs` and the run view show what an agent thought (T-394).

## v0.12.10 (2026-12-24)
- The Done column shows every closed ticket, dropped ones too (T-180).
- Slimmer top bar on phones (T-295).

## v0.12.9 (2026-12-24)
- Work without AI and waiting cards have one plain label (T-272).

## v0.12.8 (2026-12-24)
- A run's model reason says what escalated it (T-205).

## v0.12.7 (2026-12-24)
- Drop a ticket you will not do with `koi drop`, and bring it back with `koi undrop` (T-201).

## v0.12.6 (2026-12-24)
- The dashboard works with the keyboard alone (T-484).
- Watch live shows a run as plain sentences, and markdown is shown formatted (T-199, T-189).

## v0.12.5 (2026-12-24)
- Needs you says what each item blocks (T-188).
- The old dashboard pages are gone; use the `koi` commands (T-482, T-483).
- Shorter status, ticket card and tables with bars and short words (T-486, T-487, T-488, T-491).

## v0.12.4 (2026-12-24)
- "What do you want to build?" creates a project from the dashboard (T-479).
- Cleaner Board, Dependencies, Queue and ticket view.
- New weekly architecture review; it uses tokens, turn it off with `koi config set architecture_review.enabled false` (T-474).

## v0.12.3 (2026-12-24)
- New dashboard Home and top bar (T-477).
- Commands for everything the old pages did (T-476).
- House rules per project, and agents can propose them (T-471, T-472).
- Setup asks which AI tool you use: claude, codex or local-ai (T-500, T-502, T-503).
- `koi doctor` checks only the tools you use (T-501).

## v0.12.2 (2026-12-24)
- Help and docs name the AI tool, not only Claude (T-433).

## v0.12.1 (2026-12-24)
- New projects run one agent per file (`limits.max_same_file` 1); existing ones keep their limit (T-389).

## v0.12.0 (2026-12-24)
- Code is written and reviewed on Opus for medium and large tickets, which costs more; `models.quality_bias: cost` is the old way (T-388).
- koi can read copies of data from another machine (`data.remote`) (T-496, T-498).

## v0.11.1 (2026-12-24)
- Every ticket that needs you shows in all places (T-499).

## v0.11.0 (2026-12-24)
- Open agent screenshots from the kAI panel.
- Agents get a copy of remote data (T-497).
- Agents can read notes from outside the repository (`knowledge.sources`) (T-495).

## v0.10.51 (2026-12-23)
- Closing or pausing a ticket stops its agent (T-469).
- Releases work without a CHANGELOG.md; with `git.release: auto` such projects now release by themselves.

## v0.10.50 (2026-12-23)
- Work without AI shows as running (T-441).

## v0.10.49 (2026-12-23)
- Approval gates and deploys (`commands.deploy`); environments set earlier go live at the next merge or release (T-461, T-464, T-465, T-466).
- A weekly job keeps the agent tools up to date; `runner.tool_versions: pinned` turns it off.

## v0.10.48 (2026-12-23)
- The usage kept for you now also stops running agents.

## v0.10.47 (2026-12-23)
- The speed panel shows usage while all agents are busy.

## v0.10.46 (2026-12-23)
- No more warnings about roles your workflow does not start.

## v0.10.45 (2026-12-23)
- koi goes on by itself after a usage reset; `koi resume --force` checks at once.
- Deploy environments can be described in `commands.deploy` (T-460).

## v0.10.44 (2026-12-23)
- Ctrl+click opens links in kAI.

## v0.10.43 (2026-12-23)
- kAI opens without a Claude token; it now sends Anthropic usage statistics, agents do not.

## v0.10.42 (2026-12-23)
- A deleted project no longer stops the others.

## v0.10.41 (2026-12-23)
- Bigger text in the kAI panel.

## v0.10.40 (2026-12-23)
- `/exit` really leaves kAI.

## v0.10.39 (2026-12-23)
- Faster merge tests; only Claude runs wait for Claude usage (T-432).

## v0.10.38 (2026-12-23)
- Fixed local AI runs; set `local.wire_api: chat` only with an old `CODEX_VERSION`.
- kAI opens in the dashboard (Ctrl+Shift+K) (T-455).

## v0.10.37 (2026-12-23)
- The dashboard server can run kAI's terminal (T-454).
- Codex and local-ai tools can name their own model tiers (T-431).
- Fewer refused file reads for agents.

## v0.10.36 (2026-12-23)
- Simpler merging that cannot lose work.
- Answer planner questions in the dashboard (T-409).
- `koi doctor` checks your local AI server (T-430).

## v0.10.35 (2026-12-23)
- Flaky or slow merge tests no longer send tickets back.

## v0.10.34 (2026-12-23)
- kAI's container runs a terminal server (T-453).
- Fixed: some commands could delete a merge checkout under test.

## v0.10.33 (2026-12-23)
- Merge conflicts finish much sooner.
- New agent tool `local-ai` for your own model server (T-429).
- Answer planner questions in the terminal (T-408).

## v0.10.32 (2026-12-23)
- Thinking effort per role and ticket size (`models.effort`) (T-393).
- The planner works alone by default and asks only when a wrong guess is costly (T-407).
- `koi init` opens kAI to set up a project; `koi chat` opens it any time (T-456, T-452).
- Fixed: false "Docker cannot start containers" alert (T-458).

## v0.10.31 (2026-12-23)
- A ticket shows in Building as soon as a coding role starts (T-457).

## v0.10.30 (2026-12-23)
- Claude's usage limit no longer counts as a failed attempt.

## v0.10.29 (2026-12-23)
- Agents can ask for data, and you choose what they may use (`runner.mounts`) (T-421, T-422).
- koi measures reverts and later bugs; diffs that delete unrelated code go back (T-390).
- The Queue shows the merge queue (T-446).
- Short reasons why koi slows or stops (T-377).

## v0.10.28 (2026-12-23)
- Settings tab grouped, detected values marked.

## v0.10.27 (2026-12-23)
- Reviews get more turns and may run read-only commands.

## v0.10.26 (2026-12-23)
- Status names the limit tickets really wait for (T-410).

## v0.10.25 (2026-12-23)
- Fixed: run copies are removed on every ending (T-399).

## v0.10.24 (2026-12-23)
- Broken ticket files are reported with a fix (T-397).

## v0.10.23 (2026-12-23)
- koi can start your app inside agent containers (`runner.app_command`) (T-423).
- Brain upkeep fixes paths of moved files (T-364).

## v0.10.22 (2026-12-23)
- Fixed: long titles and drawer screenshots (T-316).

## v0.10.21 (2026-12-23)
- Only `http(s)` pull request links are clickable (T-315).

## v0.10.20 (2026-12-23)
- Ticket proof shows in `koi show`, the ticket view and the board (T-417).
- `koi init` finds test commands in more CI files (T-282).

## v0.10.19 (2026-12-23)
- Projects without a `workflow:` key now run `lean`; set `workflow: standard` for the old stages (T-414).
- Coding runs need proof (`proof.mode`) (T-416).
- Agents can use real data (`runner.mounts`), found by `koi init` (T-419).

## v0.10.18 (2026-12-23)
- Core for real data and proof (T-418, T-415).
- Codex runs work with default model tiers (T-403).

## v0.10.17 (2026-12-23)
- Full checks and merges follow one order (T-445).
- New `builder` role and `lean` workflow preset (T-411).

## v0.10.16 (2026-12-23)
- Internal changes only.

## v0.10.16 (2026-12-23)
- Codex runs use their own login (T-402).
- The planner investigates bugs first (T-392).

## v0.10.15 (2026-12-23)
- Passed checks are kept, and pause times match everywhere (T-444, T-440).

## v0.10.14 (2026-12-22)
- Dashboard times follow your timezone (T-439).

## v0.10.13 (2026-12-22)
- Fixed: white popups in the dark theme (T-427).

## v0.10.12 (2026-12-22)
- Bad YAML from an agent no longer loses the run (T-376).

## v0.10.11 (2026-12-22)
- The `sonnet` and `opus` aliases now run 5.6; rebuild with `koi system image build` (T-401).

## v0.10.10 (2026-12-22)
- `koi doctor` checks CI runtimes where they run (T-395).

## v0.10.9 (2026-12-21)
- Much faster commands and board (T-391).

## v0.10.8 (2026-12-21)
- Plain, tidy terminal output with tables and `--json` (T-383).

## v0.10.7 (2026-12-21)
- New smaller command line; old names still work (T-210).
- MCP usage reports (T-373).

## v0.10.6 (2026-12-21)
- MCP health checks: `koi mcp test`, doctor, dashboard, and runs wait for a healthy server (T-367 to T-372).

## v0.10.5 (2026-12-21)
- `koi doctor` checks that all parts run the same koi code (T-357).
- Docs are split into `docs/` pages (T-311).
- Agents must test every affected runtime (T-356).

## v0.10.4 (2026-12-20)
- A pause says why and until when, everywhere (T-365).

## v0.10.3 (2026-12-20)
- Files that grow too large are flagged, never blocked (T-355).

## v0.10.2 (2026-12-20)
- Long brain notes are split, not rejected (T-362, T-363).

## v0.10.1 (2026-12-20)
- Running out of turns moves to a stronger model (T-358).

## v0.10.0 (2026-12-20)
- New Queue tab and `koi queue` with the reason each ticket waits (T-329, T-330).
- koi says why it is not at full speed (T-299).

## v0.9.0 (2026-12-19)
- One ticket view for tickets, runs and commits (T-258).
- Resolver effort is shown, and repeated conflicts are avoided (T-308, T-309).

## v0.8.0 (2026-12-19)
- Fixed: two releases at once no longer wipe each other (T-338).
- Tickets that conflict twice on the same files land together (T-308).

## v0.7.5 (2026-12-19)
- Internal changes only.

## v0.7.4 (2026-12-19)
- Fixed: Docker or startup failures no longer count against a ticket (T-335).
- Light mode has a light top bar and menu (T-314).

## v0.7.3 (2026-12-19)
- Fixed: a resolved merge survives a restart (T-336).

## v0.7.2 (2026-12-19)
- Fixed: the dashboard shows the real koi version (T-333).

## v0.7.1 (2026-12-19)
- Fixed: `koi up` skipped 12 routine steps, such as config reload and the digest.
- koi alerts when a routine keeps failing; each ticket gets at most 3 conflict resolver runs (T-305, T-307).

## v0.7.0 (2026-12-19)
- Conflict resolutions are remembered and replayed (T-319).
- Clearer slow-down messages (T-298).

## v0.6.17 (2026-12-18)
- A broken Docker no longer sends tickets back (T-322).

## v0.6.16 (2026-12-18)
- Faster merge tests and releases.

## v0.6.15 (2026-12-18)
- Faster full check.

## v0.6.14 (2026-12-18)
- Fixed: a resolved merge survives a moved base (T-318, T-323).

## v0.6.13 (2026-12-18)
- A broken Docker pauses koi instead of failing tickets (T-321).

## v0.6.12 (2026-12-18)
- `koi doctor` checks that containers start (T-320).

## v0.6.11 (2026-12-18)
- The full check runs on the docker runner (T-304).

## v0.6.10 (2026-12-18)
- Fixed: real version shown, no more "null" in the dashboard (T-139).

## v0.6.9 (2026-12-16)
- Cleaner dashboard lists, a phone board with one stage at a time, and a Maintenance tab (T-258, T-259, T-263).
- Turn limits are learned per role (T-281).
- Merge stages and timings are shown (T-294, T-270).

## v0.6.8 (2026-12-16)
- Tighter week pacing (T-297).

## v0.6.7 (2026-12-16)
- Merges finish before new work starts (T-300).

## v0.6.6 (2026-12-16)
- koi's own problems show as alerts, never as tickets on your project (T-267).
- Faster, safer merge queue (T-292, T-293).

## v0.6.5 (2026-12-16)
- Pastel koi colours and better Settings on phones (T-276, T-260).

## v0.6.4 (2026-12-16)
- Smarter model escalation (T-290).
- Idle koi files ideas from project signals (T-266).

## v0.6.3 (2026-12-16)
- A waiting conflict no longer blocks other merges (T-291).

## v0.6.2 (2026-12-16)
- Choose the agent CLIs in the image and a tool per stage (T-099).

## v0.6.1 (2026-12-16)
- Skills settings in the dashboard (T-245).

## v0.6.0 (2026-12-16)
- `koi ci-check` runs your CI checks locally, detected from CI files (T-277, T-279).
- A run out of turns is continued instead of failing (T-280).

## v0.5.23 (2026-12-16)
- Fixed: auto-release waits for unfinished parent ideas.

## v0.5.22 (2026-12-16)
- `koi issues sync` and `koi jobs list` (T-225, T-262).

## v0.5.21 (2026-12-16)
- New status card on the dashboard Home (T-257).

## v0.5.20 (2026-12-16)
- Faster merge tests (T-269).

## v0.5.19 (2026-12-16)
- Agents can report follow-up ideas (T-265).

## v0.5.18 (2026-12-16)
- Internal changes only.

## v0.5.17 (2026-12-16)
- Optional issue mirror (T-224).

## v0.5.16 (2026-12-16)
- Dashboard regrouped into five places (T-256).

## v0.5.15 (2026-12-16)
- koi can file its own idea tickets (T-264).

## v0.5.14 (2026-12-16)
- koi runs the full test suite once; agents run related tests (T-268).

## v0.5.13 (2026-12-15)
- Test sweeps and the solo lane are on by default; turn them off with `sweep.enabled: false` or `lane.solo: false` (T-254).

## v0.5.12 (2026-12-15)
- Light and dark theme on the dashboard (T-255).

## v0.5.11 (2026-12-15)
- Test sweeps no longer block koi (T-253).

## v0.5.10 (2026-12-15)
- Internal changes only.

## v0.5.9 (2026-12-15)
- Old agent images are rebuilt when they lack the browser label (T-246).

## v0.5.8 (2026-12-15)
- The dashboard stops with `koi down` and says when koi is not running (T-249).

## v0.5.7 (2026-12-13)
- Internal changes only.

## v0.5.6 (2026-12-13)
- `koi skills` manages skills (T-243).

## v0.5.5 (2026-12-12)
- Bundled `ui-ux-pro-max` skill for the `uiux` role (T-244).

## v0.5.4 (2026-12-12)
- Agents are told whether they have `koi-shot` (T-229).

## v0.5.3 (2026-12-12)
- koi rebuilds a stale agent image by itself (T-227, T-228).

## v0.5.2 (2026-12-12)
- Skills per role or workflow stage (T-242).

## v0.5.1 (2026-12-12)
- Similar human actions are merged into one (T-230).

## v0.5.0 (2026-12-12)
- Optional fast lane for small tickets (`lane.solo`).

## v0.4.4 (2026-12-12)
- Fixed: a merged ticket with a misplaced CHANGELOG line is still released (T-241).

## v0.4.3 (2026-12-12)
- Overhead panel in the dashboard; the planner splits less (T-237).

## v0.4.2 (2026-12-12)
- `koi cost --overhead` and `koi why T-N` (T-236).

## v0.4.1 (2026-12-12)
- Bug fixes go first in the queue, then priority (T-232).

## v0.4.0 (2026-12-12)
- Internal changes only.

## v0.3.12 (2026-12-12)
- Budgets and doctor checks per tool (T-098).

## v0.3.11 (2026-12-12)
- The status says why fewer agents run (T-221).

## v0.3.10 (2026-12-12)
- Agents check UI changes with screenshots (T-185).

## v0.3.9 (2026-12-11)
- `billing.pace: even` paces the week too (T-209).

## v0.3.8 (2026-12-11)
- The agent image has a headless browser; `--no-browser` skips it (T-183).

## v0.3.7 (2026-12-11)
- `koi doctor` explains `/usage` problems (T-219).

## v0.3.6 (2026-12-11)
- Unknown reset times are shown (T-218).

## v0.3.5 (2026-12-11)
- With no reset time, even pacing runs one agent (T-217).

## v0.3.4 (2026-12-11)
- Fixed usage reading; conflict rules no longer freeze koi (T-214, T-216).

## v0.3.3 (2026-12-11)
- Merge tests run in the background (T-213).
- You, not koi, are the commit author by default (`git.commit_identity`) (T-206, T-208).

## v0.3.2 (2026-12-11)
- Internal changes only.

## v0.3.1 (2026-12-11)
- The dashboard no longer says "not running" while koi is busy (T-187).

## v0.3.0 (2026-12-11)
- Guide for writing your own executor (T-097).

## v0.2.5 (2026-12-11)
- MCP tab in the dashboard (T-195).

## v0.2.4 (2026-12-11)
- `uvx` is in the agent image for stdio MCP servers (T-196).

## v0.2.3 (2026-12-11)
- MCP servers for agent runs, per workflow stage, with import of existing ones (T-191, T-193).
- Dashboard test sweeps panel (T-169).

## v0.2.2 (2026-12-11)
- `koi mcp` manages MCP servers; settings show where each value comes from (T-192, T-136).

## v0.2.1 (2026-12-11)
- Fixed: `koi release` while koi is up restarts it on the new version (T-137).

## v0.2.0 (2026-12-11)
- Phone access: opt-in dashboard on your network with pairing (T-161, T-162, T-163).
- Codex as agent tool and `fallback_tool` while Claude is paused (T-175, T-177).
- New automatic release rules: a finished feature triggers a release (T-181).
- Hotfix tickets get their own patch release (T-124).
- Test sweeps, digest, idle jobs and brain upkeep without AI (T-165, T-168, T-170).

## v0.1.3 (2026-12-10)
- A usage pause stops only AI stages (T-164).
- Commits credit the requester (T-140, T-141).

## v0.1.2 (2026-12-10)
- Tickets further along go first (T-132).

## v0.1.2 (2026-12-10)
- Bug tickets go first and release right after merging (T-129, T-130).
- Split tickets show as `split` until all parts are done (T-131).
- `defaults:` in `koi.yaml` apply to all projects; top-level `max_parallel` is now per project (T-133).

## v0.1.1 (2026-12-10)
- Your own workflow stages, role prompts and command stages (T-088 to T-095).
- Agents list steps only you can do under "Needs you" (T-104 to T-106).
- Release at once when no tickets are open (T-128).

## v0.1.0 (2026-12-10)
- `workflow:` config with presets (T-087).

## v0.1.0 (2026-12-10)
- First release: agents, board, dashboard, Telegram, releases, self-update and `install.sh`.
- `koi init` detects your setup; `koi config` edits settings (T-071, T-077).
- Usage pacing, model choice and merge-conflict resolution (T-069, T-075, T-083).
- The first start moves an old flat `~/.koi` to `config/`, `projects/` and `state/` (T-033, T-034).

## 0.1.0 (2026-12-08)
- First version: board, coordinator, budgets (subscription via `/usage`, API caps), Docker and local runners, role prompts, CLI. Then CI (T-001), `koi doctor` (T-002) and the `ops` refactor (T-007), built by koi itself.
