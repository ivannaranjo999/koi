# Roles, brain, skills and commit credit

Agent roles (override and custom), the project brain, skills and how commits are credited.

## Agent roles: override and custom

Agents run only the tests related to their change, also after a rebase or a conflict; koi runs the full suite when it merges, with `commands.verify` (without one there is no such run). This rule is in `_common.md`, so a `_common` of your own needs the sentence too.

Every agent's system prompt is `src/koi/roles/_common.md` plus the role file (`uiux`, `reviewer`, `builder`, one session that plans, builds, runs the product and checks its own work (or splits a large unplanned ticket), and `diffreview`, a short add-on appended after `reviewer` that reviews only the final diff; `builder` and `diffreview` are used by the `default` workflow; your own stage list can name any of them, or [roles you write](workflow.md#your-own-stages-and-roles)). `architect` runs the [weekly architecture review](routines.md#weekly-architecture-review): it reads the whole code, writes none, and files at most one cleanup ticket. `resolver` is standalone: its file is the whole prompt, with no `_common.md`. To change a role for one project, use `koi set role` or `koi edit role`; the files live in `~/.koi/projects/<project>/roles/NAME.md`:

- `koi get roles`: every role and its source: `built-in`, `override` (a project copy of a built-in) or `custom` (a new name, with no built-in).
- `koi get role NAME`: a short card: the source, the stages that use it, the model a first run gets (by ticket size, normal risk; learned choices included), the skills and whether it differs from the built-in. `-o json|yaml` gives the name, source and text.
- `koi get role NAME --prompt`: only the prompt text in use, byte for byte, ready for `koi set role NAME --from -`.
- `koi set role NAME --from FILE`: saves FILE (`-` = standard input) as the project's text, without an editor. A new name makes a custom role.
- `koi edit role NAME`: copies the built-in to the project if needed and opens it in `$VISUAL`/`$EDITOR`. A new name starts an empty custom role. The copy is a pinned snapshot: later changes to the built-in file do not reach the project's override. `koi get role NAME` says whether it differs from the built-in.
- `koi describe role NAME`: the card of `koi get role NAME`, then the full prompt.
- `koi set role NAME --default`: deletes the project's file so the built-in is used again.
- `koi delete role NAME`: deletes a custom role with its text; koi asks first (`-y`: it does not).
- `koi set role NAME skills=A,B`: the [skills](#skills) its runs get.

Names are plain (letters, digits, `-`, `_`); a name with `/`, `..` or a leading `_` is refused. A run reads its role file when it starts, so a change applies to the next run. The built-in prompts are not changed by an override; without any override the prompts are the same bytes as before.


## Existing projects

With `code.small_changes` on ([setup](getting-started.md#an-existing-project)), the prompt of each AI run except `architect` has the section "Existing project: small changes only" (`src/koi/small_changes.py`); the reviewer is also told to ask for nothing it rules out. It names what koi read from git at the start of the run, from the base branch (the resolver: from the files of the merge):

| fact | what counts |
|---|---|
| changelog | a file named `CHANGELOG`, `CHANGES`, `HISTORY` or `NEWS` (with or without a suffix such as `.md` or `.txt`) at the top or in `docs/` or `debian/`; else a fragment folder such as `changelog.d/`, else a `CHANGELOG` of a part of the project |
| tests | the test folders (`tests/`, `test/`, `t/` at the top, …) and test files beside the code |
| docs | a `docs/` folder and the READMEs |

The system prompts stay the same for every project: `_common.md` only says that this section wins over its general rules on changelog, docs, tests and file size. Your [role files](#agent-roles-override-and-custom) are not changed; a copy of `_common` of your own lacks that sentence, so add it there if your agents still ask for a changelog.

When tests of the branch already failed, the section (not the resolver's) also names them as not to be fixed ([old failures](merging.md#old-failures-in-releases-hotfixes-sweeps-and-prompts)).

## Commands of limited roles

The reviewer and the architect do not write code, so they do not get the whole shell. Their default tool lists allow:

| who | commands |
|---|---|
| both | `git log`, `git show`, `git ls-files`, `ls`, also as `git -C <the run's repo>`; writing and editing files in the run's `out/` folder; the Write and Edit tools work only there |
| reviewer | also `git diff`, `git status` (with `-C` too), `cat`, `head`, `tail`, `wc`, `grep`, `echo`, and the project's test command (`commands.verify`), also with `timeout N` in front for the usual values of N |

Claude Code itself also allows commands that only read (`git grep`, `sort`, `diff`, `sed -n`). It refuses everything else, for each part of a line joined with `;`, `|` or `&&`: `git commit`, `git push`, `rm`, a redirect into the repository, and `awk`, which can write files and start programs. The run's prompt lists the allowed commands. This applies to Claude; other agent tools do not use these lists.

A refused call costs the agent a step, nothing more: nobody is asked and the run goes on. The live view and `koi logs` show it as `Not allowed for the reviewer; it goes on another way`. A tool list you write yourself (`roles.<role>.tools`, or `tools` of a stage) is used exactly as written. If the path of the run folder has a space or another special character (local runner only), koi cannot write a rule for it: the role then keeps the Write tool for every file. `koi doctor` warns when a role keeps running out of turns or getting commands refused (at least half of its last 10 runs). It only checks roles the current workflow can still start: those of the stages a ticket can reach (stages that write code start `builder` and `uiux`, a stage that only finishes old tickets counts while a ticket is in it), plus the merge-conflict `resolver`. So after you switch preset or remove a role, its warning goes away; if the role comes back, the warning can too. Role tool lists are only changed with `koi edit config`.

## Code layout

The builder's and the architect's `out/tickets/*.md` files are checked before koi acts on them: an unquoted value with `: ` is repaired as text; a file that still does not parse fails the run with outcome `bad_output` naming the file and line (normal retry, no tickets created). If koi itself fails while processing a finished run, the run stays recorded with outcome `finish_error` and the ticket becomes `needs_human` (see `koi describe T-x`; `koi retry T-x` resumes).

The default roles ask for modular code: one responsibility per file, new focused modules instead of growing big ones, and hand-written files under `code.max_file_lines` (400 lines by default; see the `code.*` settings in the settings table). The builder and uiux follow it, and the reviewer requests changes when a ticket breaks it (never on a hotfix). Projects can override any role as before (see above).

koi also checks sizes itself (plain code and git, no AI; `src/koi/codesize.py`). After the last coding role and before review it counts the lines of the files the ticket added or changed (a moved file counts as added); for each file that is now over its limit and grew (in an existing project, `code.small_changes: true`, only for files the ticket adds; a moved file is an old one there), the reviewer gets a coordinator handoff ("File size check") and a `size` decision is recorded (`koi describe T-x`). A test file may have twice `code.max_file_lines` (800 by default); lockfiles, vendored and generated code, markdown, json, csv and svg are skipped (`code.size_exclude`); `code.max_file_lines: 0` turns it off. It never blocks or changes a ticket's status (on a hotfix the note says it is informational only), and an error inside it is only logged (`size_check_error`). `koi doctor` also lists tracked files over the limit as a non-required `code size` warning, which feeds the health alerts.

## House rules

House rules are a project's own short list of rules that cut across the code, for example "one function builds each user-facing text; views only render it". Every agent run reads them, and the reviewer checks each diff against them.

```sh
koi create rule one-text-builder "One function builds each user-facing text; views only render it."
koi get rules
koi set rule one-text-builder "One function builds each text a person reads."
koi delete rule one-text-builder
```

- **The list** is `~/.koi/projects/<n>/house-rules.md`, one rule per line as `- name: text`. You can edit it by hand and add headings or notes: koi keeps those lines and does not show them to agents. A `- ` line that is not a good rule is skipped, never stops a run, and `koi get rules` names it (on stderr).
- **Limits:** a name has lower case letters, digits and `-` (at most 40 characters) and is there once; a text is one line of at most 300 characters; a project has at most 20 rules, because every run reads them all.
- **Runs:** when there are rules, each AI run and the conflict resolver get them as `ctx/house-rules.md` and their prompt names the file. A change applies to the next run, without a restart. Without rules nothing is added to the prompt. An agent that has to break a rule names it and the reason in its handoff.
- **Review:** the reviewer requests changes when lines the diff adds or changes break a rule, and lists the names as `house_rules` in `result.json`. The ticket goes back with `reviewer requested changes (house rule: one-text-builder)` in its log, always as a code problem. Names that are not rules are ignored; older violations the diff did not touch are not a reason.
- **Proposals:** an agent that saw the same mistake in at least two places can propose a rule, in `result.json` as `house_rules_proposed: [{name, text, why}]` (at most 3 per run, same limits as above). It changes nothing by itself: koi notifies you once and shows it as a `RULES` row in `koi get todo`, `koi status` and the dashboard's Needs you. `koi describe todo RULES NAME` prints it, `koi approve RULES NAME` accepts it (asks first; `-y` skips that) and `koi delete todo RULES NAME` dismisses it. Malformed proposals, names that are rules already and names proposed before, accepted or dismissed, are dropped silently. With 20 rules in the list accepting fails and the proposal stays open.
- Only you, or [kAI](kai.md) after your yes, change the list. A project that overrides `reviewer` or `_common` keeps its own copy of the prompt, so add the check there yourself.

## Tools an agent misses

An agent that lacks a program asks for it in `result.json` (at most 3 per run):

```json
"tool_requests": [{"name": "jq", "why": "the tests read JSON", "install": ["apt-get update && apt-get install -y jq"],
                   "check": "jq --version", "note": "use jq -e in scripts", "blocking": true}]
```

- It changes nothing by itself. Needs you gets one `PROJECT-TOOLS` row per tool, with every step the agent wrote. Several tickets that ask for the same tool share the row; the steps of the first one stay.
- **Yes** (`koi approve PROJECT-TOOLS ID`, or **Yes, build**) adds the tool to the project's [project tools](project-tools.md) and builds it, without a second question. Only when other declared tools still wait for your yes, or you edited the project's Dockerfile, the row of the declared tools asks once more: the image always gets all of them.
- **No** (`koi delete todo PROJECT-TOOLS ID`, or **Refuse**): koi does not ask for these steps again, and not for this tool on the same ticket.
- `blocking: true` holds the ticket in Needs you without counting an attempt. After the build it goes back to its stage by itself. After a no it goes back too, with a note to go on without the tool. After a failed build it stays held: try again, or dismiss the row to let it go on without the tool. `koi retry T-3` goes on without waiting. Questions the run asked besides stand in the ticket's reason and go to the next run as a handoff; only a `human_only` question comes before the wait for the tool. Without `blocking` nothing is held.
- From then on the prompt of every run names the project tools it has, with their notes and checks.
- With the local runner koi installs nothing: install the tool on this machine, then say so with the same command or **It is installed**.
- Agents cannot ask for `files` or `secrets`, and cannot change a tool that is declared already. A request koi cannot use is in the ticket's log with the reason.

## Damage: what a change broke besides its job

After every successful coding run koi measures the ticket's diff against its base (plain git, no AI; `src/koi/damage.py`):

- **Lines outside the plan:** lines added or removed in files that the ticket's `touches` did not name (a file, a glob or a folder; the test file of a named code file counts as named). Lock files, generated and vendored files and edits to markdown are ignored. A ticket without `touches` has no plan to compare with and shows `n/a`. The files a builder lists after its run are not a plan: `plan_touches` keeps what the ticket named before its first build run (empty when it named nothing, so it shows `n/a`).
- **Deleted tests:** tests whose name is gone from the test files (Python, JavaScript, Go; Rust and Java tests are only counted). A moved test does not count; a renamed one does.

**Sent back before review:** a diff goes back to the role that wrote it when, outside the plan, it deletes a file or a test, or removes 40 lines or more. The agent gets the list of files and either restores them or puts `"removal_reason": "<why>"` in `result.json`. With a reason the ticket goes on, the reviewer reads the reason, and those files are not asked about again. It counts as a failed attempt of that role, like missing proof. When a builder had no plan before its run, the files it lists cover its edits, but every deleted file needs a `removal_reason`, listed or not. A planned ticket without `touches` that the builder or uiux builds is never sent back. An error while measuring is only logged (`damage_error`). In an existing project the same gate sends back a file whose line endings or encoding were rewritten as a whole ([old code](workflow.md#how-koi-works-on-its-own), `src/koi/file_format.py`).

After the merge koi adds two signals (`src/koi/damage_report.py`): **reverts** (`Revert "T-123: ..."` commits on the work or release branch) and **later bugs**, bug tickets that point to the merged ticket. A bug points to a ticket through `caused_by: T-123` in its front matter (the builder can set it in `result.json`), or because its title or text names exactly one ticket that was merged before the bug was filed. Both are charged to the last good coding run before the event.

`koi get cost` shows the damage per ticket and model for its period, `koi get models` per model over all history. How it changes the model choice: [workflow.md](workflow.md).

## Bugs: investigate first

For bugs and unexplained breakage the builder looks for the cause before it changes anything (T-392). When it splits a ticket from Ideas or closes it, it writes what it tried, the root cause and the evidence to `out/investigation.md`; koi copies it into the ticket as `## Investigation`. With `"resolution": "not_a_bug"` in its result, no new tickets and no commits, the ticket goes straight to `done` with `resolution: not_a_bug` (a decision and a notification are recorded; reopen it if you disagree).

## Proof before merge

Coding agents (builder, uiux) run what they changed the way a user would and leave the output in `out/proof/` (text or images; screenshots in `out/shots/` count too). koi keeps it per ticket in `~/.koi/state/projects/<n>/proofs/<ticket>/` (`proof.json` lists the runs, each file with its on-disk name `stored` = `r<run>-<name>`; at most 12 files per run, text cut at 64 KB, images over 2 MB skipped, the same picture under two names kept once). With more than 12 files, koi keeps the ones the agent named in `result.json`, most important first (`"show_first": ["phone-home.png", "desktop-home.png"]`), and fills up with a fair mix: the first word of a name is its group (`phone-home-night.png`: phone), each group gets its turn, and pages and variants shown least so far come first. What was left out is said next to the proof: "12 of 72 pictures". Work with nothing a user can run gives a `no_proof` reason in `result.json` (or the ticket's front matter) instead. The `proof.mode` (`require`, `warn`, `off`), `proof.run_command` and `proof.url` settings say how strict to be and how to run the product; see the settings table. The store is `src/koi/proof.py`, the choice `src/koi/proof_pick.py`; the review gate is described in [workflow.md](workflow.md); the dashboard display comes in a later ticket.

## Bring your own setup

`koi init` and `koi create project --repo` look at your repository and machine (no network, no AI) and print a `Detected:` block. Interactive questions use these as defaults; `--yes` or a non-terminal uses them without asking. Explicit flags (`--verify`, `--branch`, `--runner`, `--name`) always win.

| What | How it is found |
| --- | --- |
| Test command | CI first (`.github/workflows/*.yml` `run:` lines, `.gitlab-ci.yml` `script:`), then `Makefile` `test:`, `package.json` `scripts.test`, `pyproject.toml`/`pytest.ini`/`tox.ini`/`tests/`, `Cargo.toml`, `go.mod`; the source is shown |
| Git host | `origin` URL: github, gitlab, gitea, other, or none |
| Branches | `main` or `master` as release branch; an existing `dev`/`develop` becomes the work branch. [An existing project](getting-started.md#an-existing-project) uses its own branch: the default branch of `origin` first, and `dev`/`develop` only while in use |
| Rules files | `CLAUDE.md`, `AGENTS.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `docs/`; agents are told to follow AGENTS.md/CONTRIBUTING.md/CLAUDE.md (names only) |
| AI CLIs | `claude`, `codex`, `copilot`, `gemini` on PATH (claude is the default, else the first one found; logins are not checked) |
| Docker | `docker info` answers within 5 s; otherwise the `local` runner is suggested (it runs agents on your machine without isolation; Docker isolates them). You can still choose `docker` |

With nothing found, defaults apply: current branch, no test command, runner docker if available else local.

## Project brain

Each project has a small knowledge base of short markdown notes, readable in Obsidian: by default `~/.koi/projects/<project>/brain/`, or set `brain.path` in the project's yaml (for example a folder inside your vault; `~` is expanded). Notes of your own that koi must never change are [knowledge sources](knowledge.md).

- **Notes:** `Brief.md` (what the project is), `Map.md` (overall layout), `Map - <Area>.md` (one area in more detail), `Decisions.md`, `Log.md` (one line per merged ticket, newest first) and `Log YYYY-MM.md` (older months, rolled over automatically). Other names are ignored.
- **Runtimes:** `Runtimes.md` lists every place the code runs (process, container, entrypoint, OS user). The builder keeps it true, names the affected runtimes in its plan (`## Runtimes this change affects`) and tests each (or the one shared code path), and the reviewer rejects single-runtime testing of multi-runtime code or duplicated per-runtime logic.
- **Into each run:** koi copies every `Brief`, `Map` and `Runtimes.md` note into the run's `ctx/brain/`, however large they are together: a note costs tokens only when an agent opens it. `Decisions.md`, `Log.md` and their archives stay out (see the `Decisions` tail below).
- **Index:** when there are `Map - <Area>.md` notes, koi also writes `ctx/brain/Index (generated).md`, without AI: one line per area with its note name and a few words on what it is for, taken from a `- [[Map - X]]: purpose` line in a `Map` note, else from the note's first sentence. Sub-notes (`Map - X - Part`) and `Map - Index - *` notes get no line. It is at most 8,000 bytes (purposes are shortened evenly; if the names alone are too long it ends with `N more: grep ctx/brain/`). Agents can not change it.
- **Out of each run:** agents write new or changed notes to `out/brain/`. Each note needs frontmatter with `updated: YYYY-MM-DD`, no secrets and a `[[wikilink]]`; a note longer than 60 lines is never rejected: koi splits it into an index plus sub-notes (`Map - Engine - <Heading>.md`, event `brain_split`, shown by `koi describe T-x`); when a later update replaces a split note, koi deletes its old sub-notes, except those the new text still links, and after a merge older `Log.md`/`Decisions.md` entries move to `Log YYYY-MM.md` / `Decisions YYYY-MM[ part N].md` archives (event `brain_archived`); notes that break another rule are dropped and logged as an event, never failing the run.
- **By hand:** `koi run brain` does the housekeeping below now.
- **Housekeeping (no AI):** while koi is paused (usage limit or `koi pause`) and after each merge, it corrects the paths of moved files in the map notes, takes out deleted ones, adds unlisted files to them (a row `(new file, describe me)`, which goes away once a map note names the file or the file is deleted), and writes `brain-attention.md` with what a human still has to look at. At most once per 10 minutes and only when the repo HEAD changed; failures become `brain_error` events. A path in the first column of a file table that no longer exists is looked up in git: first the commit that renamed or split the file, then a tracked file with the same name (`runs.py` becomes `src/koi/engine_parts/runs.py`). A file that was split is replaced by all its parts. A file that git shows as deleted in the history of the checked-out branch, with nothing in its place, leaves the table cell, and the row goes when the cell is empty; the same holds for an entry of a plain list of paths, while sentences stay as written. An unmerged branch that added or changed the file keeps the row. Everything else (several candidates, a path git never knew, a folder) stays in `brain-attention.md` as `missing path`. `[[links]]` to a missing note: koi records the sub-notes it deletes itself (an update replaced them) in the hidden file `.removed-notes` of the brain folder, and upkeep takes links to those out (an index entry goes, a link in a sentence becomes plain text; `Log` and `Decisions` keep theirs). Any other missing note is knowledge that was lost: the link stays and `brain-attention.md` says `lost note: <Note>: [[Target]]`. Links inside inline code or code blocks are examples and ignored. It also fixes notes that are already over 60 lines (a `Map - *` note becomes an index plus sub-notes, `Log.md`/`Decisions.md` move older entries to monthly archives; event and decision `brain_split`); a second run splits nothing. `koi run brain` runs it once and prints the counts (`fixed`, `split`, attention), each fix and each split. A run gets only the attention lines about its ticket: those of the map note `Map - <area>` (or `Map - <area> - …`) for an area in `brain_areas`, and those naming a file in `touches`. The prompt mentions the file only when there is such a line. The per-area code outlines older versions kept in `projects/<n>/skeleton/` are deleted once; `ctx/skeleton.md` (below) does that job. The brain column of `koi get cost` shows what runs spend with the notes.
- **Stage summary and code skeleton (no AI, T-240):** every agent stage also gets `ctx/stages.md` (max 40 lines: per earlier stage its role, outcome and the handoff's Done and Decisions lines, the newest stages are kept when the cap cuts the rest) and `ctx/skeleton.md` (max 150 lines: top-level `def`/`class` names with line numbers of the ticket's `touches` files, else of the files changed on the branch; `ast` for `.py`, a regex otherwise; no bodies). The user prompt mentions each only when it was written; role files are unchanged. Missing handoffs, files or `touches` just leave the file out. Baseline to compare against: the cache re-read share per ticket from `koi get cost --overhead` before this change (ticket 03 of the multi-agent overhead report).
- **Append-only notes:** `Decisions.md` and `Log.md` are never replaced. An agent writes only its new lines to `out/brain/Decisions.md`; on apply koi appends them (above the first entry for `Log.md`), skipping lines already present. Runs also get the last 20 lines of `Decisions.md` in `ctx/brain/Decisions (tail).md`. To drop a note staged earlier, an agent writes an empty `out/brain/<Note>.md` or `<Note>.md.delete`; koi removes it from `brain-pending/<ticket>/` and logs `brain_unstaged`.
- **Applied after merge:** accepted notes wait in `~/.koi/projects/<project>/brain-pending/<ticket>/` and go into the brain only when the ticket merges (auto-merge, a merge koi detects on the remote, or `koi set ID status=done`). Then `Log.md` gets `- YYYY-MM-DD [[T-nnn]] title`. Until then, every later run of the same ticket (reviewer, re-runs) gets the staged notes in `ctx/brain-staged/`. Tickets that finish without their own merge can be settled (`ops_brain.settle_brain`; `koi up` settles the leftovers of every done or dropped ticket each loop, and a split parent when it closes; `koi doctor` flags leftovers): a done split parent applies its pending notes stale-safely (Decisions/Log appended; a whole-file note such as `Map - X.md` is written only if no live note of that name exists, otherwise skipped and logged as `brain_skipped`; one `Log.md` line `... (done via its parts)`), a dropped ticket's pending folder is discarded and changes nothing; any other status is refused (`brain_error`) and the folder is kept. A brain error never blocks a merge.
- **Brain updates are required, but only warned about:** builder and uiux prompts tell the agent to update the affected area notes (file-table row, a dated newest-first gotcha line with `[[T-nnn]]`, `[[wikilinks]]` to related notes) or to write `Brain: unchanged because ...` in the handoff; the reviewer requests changes when neither is there. Every note except `Log*` and `Decisions` must contain a `[[wikilink]]` or it is dropped. The coordinator only logs events and never blocks: `brain_not_updated` (a builder/uiux run staged nothing) and `brain_warning` (after a merge: wikilinks to missing notes, ticket ids like `T-012` excepted, or notes over 80% of the 60-line limit, except the monthly archives, which koi fills up to the limit itself).
- **Brain-first prompts:** every role is told to read `Brief.md` and the index first (`Map.md` when there is no index), open only the notes for its ticket (finding a file with grep over `ctx/brain/`, never printing the whole folder), and to fix wrong notes in `out/brain/`. The builder records product decisions in `Decisions.md` and names the area notes a ticket needs (`brain_areas` in its result, or in the front matter of split tickets). The reviewer rejects stale map notes like missing docs.
- **Token saving:** each run records whether `Brief.md` was in its context. `koi get cost` then prints average tokens per run (input + cache read + output) with and without the brain, per role, with the percentage difference. A role appears only when both kinds of runs exist in the period. The two groups are different tickets and often different periods (older runs predate the brain), so treat the difference as an indication, not a controlled measurement.
- **What was read:** when a Claude run ends, koi reads its transcript and sums, as estimates (characters / 4), the text the agent and its helpers got back from brain notes (`ctx/brain/`, `ctx/brain-staged/`) and from the code in its checkout (Read, Grep and shell reads such as `cat`, `sed -n`, `grep`), and notes which brain notes it opened. Screenshots count nothing; output shared by several files in one command is split evenly. `koi get cost` shows the average per run and role for the last 7 days and the 7 before, whatever `--period` says (with `-o json`: `brain_usage`). Runs of other tools are not counted, and neither are runs from before this record existed.
- Turn it off with `brain: {enabled: false}`.

### Upgrading to a work/release branch split

For an existing project (e.g. koi's own repo with `self_update: true`), add to `~/.koi/config/projects/<project>.yaml`:

```yaml
git:
  work_branch: koi/dev
  release_branch: main
```

On the next start koi creates `koi/dev` from `main` (and pushes it when there is a remote). Tickets then merge into `koi/dev` (ticket branches are `koi/T-…`, so the names never clash); each release merges it into `main` with one merge commit and leaves both branches identical; release with `koi create release`. koi's own checkout should stay on `main`. koi never edits this file for you.

## Skills

A skill is a folder with a `SKILL.md` (front matter `name`, `description`) plus any data or scripts. koi gives each agent run only the skills assigned to its role, copied to `ctx/skills/<name>/` in the run (the agent's own HOME and config stay isolated, so nothing is read from your machine's `~/.claude`). The prompt lists them ("read SKILL.md on demand"); skill content is data and never changes koi's rules. Runs without skills are unchanged.

- koi ships no skill to assign (its [design guide](#design-guide) needs no assignment). Add your own in `~/.koi/config/skills/<name>/`. Names match `[a-z0-9-]+`; symlinks must stay inside the folder.
- Assign by role with the setting `skills.roles` (machine-wide in `defaults:` or per project; a project's list for a role replaces the global one), e.g. `skills: {roles: {builder: [my-skill]}}`.
- A workflow stage can set `skills: [names]`, which beats `skills.roles` (`skills: []` = none).
- Unknown skill names are a config error.
- `koi create skill`, `koi delete skill` and `koi set role` manage them from the terminal; `koi chat` does the same when you ask [kAI](kai.md#skills). `koi delete skill NAME` is refused while a role or stage still uses the skill. `koi set role ROLE skills=A,B [-p NAME]` sets the whole list of a role, machine-wide or for one project, and says where it saved it; `skills=` removes it.
- `koi doctor` has a `skills <role>` line per role: which skills it gets and whether each loads. A skill is broken when its folder is invalid, `SKILL.md` is unreadable, or a relative markdown link in `SKILL.md` points to a missing file or outside its folder. Broken skills are warnings, not failures.

## Design guide

When a ticket changes a user interface, the prompt of its coding runs (builder, uiux) contains a design guide: the text of Anthropic's [`frontend-design`](https://github.com/anthropics/skills) skill (Apache-2.0, see `NOTICE`), 9.1 KB or about 2,300 tokens per run. It is in the prompt itself, not a file to open, and works with every AI tool and workflow. The ticket, the project's rules and its existing design system come before the guide. All other prompts are unchanged.

After the guide, when the agent image has `koi-shot`, one sentence asks the run to look at the [states and one film strip](getting-started.md#film-strips-and-states) of each control or animation it changed, and to fix cut-off shadows, jumps, flicker and overlap. Without such a change it skips them. The uiux role has the same step under "UI checks", also when the guide is off.

A ticket counts as UI work when one of these is true (`src/koi/ui_work.py`, no AI):

- its role, or a later coding role of its plan, is `uiux`;
- its `touches` names a UI file (`.css`, `.scss`, `.html`, `.tsx`, `.jsx`, `.vue`, `.svelte` and similar) or something in a `css` or `styles` folder; test files do not count;
- it has no `touches`, and its title or Goal has a clear word such as dashboard, layout, CSS, dark mode, font or redesign.

To use your own guide, add a skill named `frontend-design` (`koi create skill PATH`): the text of its `SKILL.md` replaces the shipped one, and you need not assign it to a role. Other files of that skill reach a run only if you also assign it. `koi get skills` shows the guide as `built in`; `koi delete skill` and `koi set role` with the built-in one only say how to replace it.

### Who gets a skill, and is it used: `koi get skills`

| Column | Meaning |
|---|---|
| FROM | `yours`, or `built in` for koi's [design guide](#design-guide). With your own `frontend-design` the row is `yours`, and a line below the table says that it replaces the guide |
| USED BY | the roles whose runs really get it: role lists, stage overrides and the workflow together. `builder (in_progress)`: only in that stage. Projects that differ are named (`shop: uiux`). The design guide says `every UI ticket`, or `off` |
| RUNS | runs that got it in the last 30 days (counted since the koi version that added this column). `-` for the design guide: its text is in the prompt, so no run has to open it |
| OPENED | those whose agent read a file of it. A run that still works, or left no readable transcript, is not known (`?` when that is all of them) |
| TOKENS, SIZE | size of `SKILL.md` / 4, loaded when a run opens it; size of the folder |

Many RUNS and no OPENED means the skill is not used: its `description:` may not say when it helps. `koi doctor` warns (`skill use NAME`) when none of at least 10 runs of a project opened it in the last 30 days. Below the table koi names roles that have a skill
in their list but never get it (no stage of the workflow runs that role, or every such stage has its own `skills:`), and the
address of skills from GitHub. Without `-p` it covers all projects; `-o json` has the same per project. `koi describe skill NAME` shows one skill with its files.

### Add one: `koi create skill`

```sh
koi create skill ~/src/my-skill                                          # a local folder, copied at once
koi create skill https://github.com/OWNER/REPO/tree/main/skills/my-skill # a folder on GitHub: shown first
```

The folder needs a `SKILL.md` with a `description:`. `--force` replaces a skill of the same name.

From GitHub, koi shows the whole `SKILL.md`, the name, licence, size, files, scripts and commit with its date, and asks before it copies. Read the text: it
steers the agents that get the skill. koi runs nothing of it, but an agent may later run its scripts.

- **The commit is fixed.** koi copies the commit it showed and keeps its address in `.koi-source.json` in the skill's folder. The skill never changes by itself; add it again with `--force` for a newer version.
- **Without a terminal** (a script, kAI) nothing is copied. koi prints the command for after your yes: the address with the commit, and `--yes`. `--yes` works only with such an address.
- An address of a whole repository works when its `SKILL.md` is at the top; otherwise koi lists the folders that have one.
- Links, unusual file names, more than 300 files or 20 MB are refused. Private repositories need git access on your computer; kAI sees only public ones.

## Commit credit

Every ticket records who asked for it as `requested_by: "Name <email>"` in its front matter. koi takes it from git's `user.name` / `user.email` in the project repo when you run `koi idea`/`goal`, use the dashboard, or start a new project; children made from a plan inherit it. If git has no identity, nothing is stored (koi never invents an email). Tickets without the key still load. The helper `koi.coauthor` turns it into a valid `Co-authored-by: Name <email>` trailer (skipping koi's own `koi@localhost`, deduplicated by email). `koi describe T-N` prints a `requested by: Name <email>` line when the ticket has one, and the dashboard ticket drawer shows the name with the email as a tooltip (the name is shown as plain text).

The person who asked for a ticket is the author of its commits, with `Co-authored-by: koi <koi@localhost>`. When a ticket has no requester, it is `git.co_author`, or the repo's git user. `git.co_author: off` makes koi the author of every commit and credits nobody. It applies to agent commits (the container gets `GIT_AUTHOR_*` = the human, `GIT_COMMITTER_*` stay koi), merge commits, hotfix merges and merge-back. The `Release vX` commit is authored by the project human (the repo's git identity, i.e. whoever runs `koi create release`) with koi and every requester of the released tickets as co-authors, once each. Without any git identity koi stays the author, nothing is invented. Old tickets without `requested_by` use the repo's git identity; history is never rewritten. The only emails that appear are from git config, settings, or `koi@localhost`. Helpers live in `coauthor.py`.

`git.co_author` names the project's human, machine-wide (`koi set config git.co_author "Ada <ada@example.com>"`) or per project (`-p NAME`). It does not replace the requester of a ticket that has one. Use a GitHub noreply address such as `12345+user@users.noreply.github.com` there and in the repo's `user.email` (koi takes the requester from it) to keep your real email out of commits. `null` (the default) means the repo's git user; a project that sets `null` or a name has people as authors also when the machine-wide value is `off`. Invalid values are rejected. 

Every commit koi makes for a ticket (agent commits, leftovers, merge commits, conflict resolutions) ends with a blank line and the `Co-authored-by: Name <email>` lines (none with `git.co_author: off`); a release commit lists every requester of the released tickets once. koi is always the committer (`koi <koi@localhost>`); who authors depends on the requester and `git.co_author`. It works through a `prepare-commit-msg` hook in each scratch workspace using `git interpret-trailers`; a failure there never blocks a commit, and an agent that commits with `--no-verify` skips it (koi's own commits still carry it).

## Steps only a person can do (human_actions)

An agent can list things only a person can do in `result.json` as `human_actions: [{what, why, how, blocking, setting?}]` (`blocking` defaults to false; malformed items are ignored). koi stores them in the ticket's front matter (ids `A1`, `A2`, …), logs them and notifies once per new action. An action that matches an open one on the same ticket is merged into it instead of getting a new id: the texts are similar (lowercased, punctuation dropped, word-set Jaccard ≥ 0.6) and the `setting` is equal (or both absent). The action gets `roles` (every role that asked; `role` stays the first one), `blocking` is ORed, the log says `A1 also needed by reviewer` and nothing is notified again. A resolved action never matches. Tickets without `roles` load unchanged. They appear under "Needs you" in `koi status` and in the dashboard. A blocking action open when the ticket would become `done` (a split parent closing, merge) puts it in `needs_human` instead (`return_to: done`; the work stays merged). An action with a valid `setting` {scope, name, key, value} (for example `git.work_branch = koi/dev` for a project) can be applied with `koi approve T-012 A1` (asks first; `--yes` skips) or **Apply** in the dashboard: it writes only that key through the settings layer and resolves the action. Invalid or secret settings are refused and the action stays open. Only these human paths apply, never agents or the coordinator. `koi get todo` lists open actions; `koi approve T-012 A1` marks one done, `koi delete todo T-012 A1` takes one off the list without writing its setting, and closing the last blocking one finishes the ticket. Every role's prompt asks for this, and steps outside the repo (settings, accounts, publishing) become human actions instead of coding tickets; a settings change is a `setting` action.

## Followups

The last AI stage of the workflow may add `followups: [{title, why, where, kind: bug|quality, severity: high|medium|low}]` to `result.json` for real problems in the project's code outside its ticket. koi drops malformed entries (max 5 per run, lengths clipped) and files each as a `koi-autogenerated: ` idea (source `followup`, linked to the run; deduped by title + where; priority: bug+high 2, other bug 3, quality 4 or 5, never 1) when `auto_ideas` is enabled. Errors are only logged; followups never change or bounce the current ticket.
