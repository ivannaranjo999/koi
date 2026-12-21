# Roles, brain, skills and commit credit

Agent roles (override and custom), the project brain, skills and how commits are credited.

## Agent roles: override and custom

Every agent's system prompt is `src/koi/roles/_common.md` plus the role file (`planner`, `programmer`, `uiux`, `reviewer`, `tester`, and `security`, a security reviewer that the engine does not schedule yet). `resolver` is standalone: its file is the whole prompt, with no `_common.md`. To change a role for one project, use `koi role`; the files live in `~/.koi/projects/<project>/roles/NAME.md`:

- `koi role list`: every role and its source: `built-in`, `override` (a project copy of a built-in) or `custom` (a new name, with no built-in).
- `koi role edit NAME`: copies the built-in to the project if needed and opens it in `$VISUAL`/`$EDITOR`. A new name starts an empty custom role. The copy is a pinned snapshot: later changes to the built-in file do not reach the project's override. `koi role diff NAME` shows that gap.
- `koi role diff NAME`: how the project's file differs from the built-in.
- `koi role reset NAME`: deletes the project's file so the built-in is used again. A custom role needs `--yes`.

Names are plain (letters, digits, `-`, `_`); a name with `/`, `..` or a leading `_` is refused. A run reads its role file when it starts, so a change applies to the next run. The built-in prompts are not changed by an override; without any override the prompts are the same bytes as before.


## Code layout

The default roles ask for modular code: one responsibility per file, new focused modules instead of growing big ones, and hand-written files under `code.max_file_lines` (400 lines by default; see the `code.*` settings in the settings table). The planner plans for it, programmer and uiux follow it, and the reviewer requests changes when a ticket breaks it (never on a hotfix). Projects can override any role as before (see above).

koi also checks sizes itself (plain code and git, no AI; `src/koi/codesize.py`). After the last coding role and before review it counts the lines of the files the ticket added or changed (a moved file counts as added); for each file that is now over its limit and grew, the reviewer gets a coordinator handoff ("File size check") and a `size` decision is recorded (`koi why`). Test files use `code.max_test_file_lines` (800); lockfiles, vendored and generated code, markdown, json, csv and svg are skipped (`code.size_exclude`); `code.max_file_lines: 0` turns it off. It never blocks or changes a ticket's status (on a hotfix the note says it is informational only), and an error inside it is only logged (`size_check_error`). `koi doctor` also lists tracked files over the limit as a non-required `code size` warning, which feeds the health alerts.

## Bring your own setup

`koi init` and `koi project add` look at your repository and machine (no network, no AI) and print a `Detected:` block. Interactive questions use these as defaults; `--yes` or a non-terminal uses them without asking. Explicit flags (`--verify`, `--branch`, `--runner`, `--name`) always win.

| What | How it is found |
| --- | --- |
| Test command | CI first (`.github/workflows/*.yml` `run:` lines, `.gitlab-ci.yml` `script:`), then `Makefile` `test:`, `package.json` `scripts.test`, `pyproject.toml`/`pytest.ini`/`tox.ini`/`tests/`, `Cargo.toml`, `go.mod`; the source is shown |
| Git host | `origin` URL: github, gitlab, gitea, other, or none |
| Branches | `main` or `master` as release branch; an existing `dev`/`develop` becomes the work branch |
| Rules files | `CLAUDE.md`, `AGENTS.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `docs/`; agents are told to follow AGENTS.md/CONTRIBUTING.md/CLAUDE.md (names only) |
| AI CLIs | `claude`, `codex`, `gemini` on PATH (claude is the default; logins are not checked) |
| Docker | `docker info` answers within 5 s; otherwise the `local` runner is suggested (it runs agents on your machine without isolation; Docker isolates them). You can still choose `docker` |

With nothing found, defaults apply: current branch, no test command, runner docker if available else local.

## Project brain

Each project has a small knowledge base of short markdown notes, readable in Obsidian: by default `~/.koi/projects/<project>/brain/`, or set `brain.path` in the project's yaml (for example a folder inside your vault; `~` is expanded).

- **Notes:** `Brief.md` (what the project is), `Map.md` (overall layout), `Map - <Area>.md` (one area in more detail), `Decisions.md`, `Log.md` (one line per merged ticket, newest first) and `Log YYYY-MM.md` (older months, rolled over automatically). Other names are ignored.
- **Into each run:** koi copies `Brief.md`, `Map.md` and the area maps listed in the ticket's `brain_areas` into the run's `ctx/brain/`, so agents read a few notes instead of exploring the repo. Area maps stop being added past `brain.max_context_bytes` (default 24000).
- **Out of each run:** agents write new or changed notes to `out/brain/`. Each note needs frontmatter with `updated: YYYY-MM-DD`, no secrets and a `[[wikilink]]`; a note longer than `brain.max_note_lines` lines (default 60) is never rejected: koi splits it into an index plus sub-notes (`Map - Engine - <Heading>.md`, event `brain_split`, shown by `koi why`), and after a merge older `Log.md`/`Decisions.md` entries move to `Log YYYY-MM.md` / `Decisions YYYY-MM[ part N].md` archives (event `brain_archived`); notes that break another rule are dropped and logged as an event, never failing the run.
- **Housekeeping and skeleton (no AI):** while koi is paused (usage limit or `koi pause`) and after each merge, it adds unlisted files to the map notes, refreshes code outlines per area in `projects/<n>/skeleton/` (`brain.skeleton`, default on), and writes `brain-attention.md` with what a human still has to look at. At most once per 10 minutes and only when the repo HEAD changed; failures become `brain_error` events. It also fixes notes that are already over `brain.max_note_lines` (a `Map - *` note becomes an index plus sub-notes, `Log.md`/`Decisions.md` move older entries to monthly archives; event and decision `brain_split`); a second run splits nothing. `koi brain maintain` runs it once and prints the counts (`fixed`, `split`, skeleton, attention) and each split. Runs get the outlines of the ticket's `brain_areas` in `ctx/skeleton/` (within `brain.max_context_bytes`) and the attention file; the prompt mentions them only when present. Each run that got outlines logs a `skeleton_context` event with the bytes. To see whether they save tokens, compare planner runs before and after enabling `brain.skeleton` with `koi cost` (the brain column).
- **Stage summary and code skeleton (no AI, T-240):** every agent stage also gets `ctx/stages.md` (max 40 lines: per earlier stage its role, outcome and the handoff's Done and Decisions lines, the newest stages are kept when the cap cuts the rest) and `ctx/skeleton.md` (max 150 lines: top-level `def`/`class` names with line numbers of the ticket's `touches` files, else of the files changed on the branch; `ast` for `.py`, a regex otherwise; no bodies). The user prompt mentions each only when it was written; role files are unchanged. Missing handoffs, files or `touches` just leave the file out. Baseline to compare against: the cache re-read share per ticket from `koi cost --overhead` before this change (ticket 03 of the multi-agent overhead report).
- **Append-only notes:** `Decisions.md` and `Log.md` (`brain.append_only`) are never replaced. An agent writes only its new lines to `out/brain/Decisions.md`; on apply koi appends them (above the first entry for `Log.md`), skipping lines already present. Runs also get the last 20 lines of `Decisions.md` in `ctx/brain/Decisions (tail).md`. To drop a note staged earlier, an agent writes an empty `out/brain/<Note>.md` or `<Note>.md.delete`; koi removes it from `brain-pending/<ticket>/` and logs `brain_unstaged`.
- **Applied after merge:** accepted notes wait in `~/.koi/projects/<project>/brain-pending/<ticket>/` and go into the brain only when the ticket merges (auto-merge, a merge koi detects on the remote, or `koi done` / `/done`). Then `Log.md` gets `- YYYY-MM-DD [[T-nnn]] title`. Until then, every later run of the same ticket (reviewer, tester, re-runs) gets the staged notes in `ctx/brain-staged/`. Tickets that finish without their own merge can be settled (`ops.settle_brain`; `koi up` settles the leftovers of every done or dropped ticket each loop, and a split parent when it closes; `koi doctor` flags leftovers): a done split parent applies its pending notes stale-safely (Decisions/Log appended; a whole-file note such as `Map - X.md` is written only if no live note of that name exists, otherwise skipped and logged as `brain_skipped`; one `Log.md` line `... (done via its parts)`), a dropped ticket's pending folder is discarded and changes nothing; any other status is refused (`brain_error`) and the folder is kept. A brain error never blocks a merge.
- **Brain updates are required, but only warned about:** programmer and uiux prompts tell the agent to update the affected area notes (file-table row, a dated newest-first gotcha line with `[[T-nnn]]`, `[[wikilinks]]` to related notes) or to write `Brain: unchanged because ...` in the handoff; the reviewer requests changes when neither is there. Every note except `Log*` and `Decisions` must contain a `[[wikilink]]` or it is dropped. The coordinator only logs events and never blocks: `brain_not_updated` (a programmer/uiux run staged nothing) and `brain_warning` (after a merge: wikilinks to missing notes, ticket ids like `T-012` excepted, or notes over 80% of `brain.max_note_lines`).
- **Brain-first prompts:** every role is told to read `Brief.md` and `Map.md` first and open only what the map points to, and to fix wrong notes in `out/brain/`. The planner records product decisions in `Decisions.md` and names the area notes a ticket needs (`brain_areas` in its result, or in the front matter of split tickets). The reviewer rejects stale map notes like missing docs.
- **Bootstrap:** if the brain has no `Brief.md`, the planner's prompt says so and its first new ticket is a small "Build the project brain" ticket that the others depend on.
- **Token saving:** each run records whether `Brief.md` was in its context. `koi cost` then prints average tokens per run (input + cache read + output) with and without the brain, per role, with the percentage difference. A role appears only when both kinds of runs exist in the period. The two groups are different tickets and often different periods (older runs predate the brain), so treat the difference as an indication, not a controlled measurement.
- Turn it off with `brain: {enabled: false}`.

### Upgrading to a work/release branch split

For an existing project (e.g. koi's own repo with `self_update: true`), add to `~/.koi/config/projects/<project>.yaml`:

```yaml
git:
  work_branch: koi/dev
  release_branch: main
```

On the next start koi creates `koi/dev` from `main` (and pushes it when there is a remote). Tickets then merge into `koi/dev` (ticket branches are `koi/T-…`, so the names never clash); each release merges it into `main` with one merge commit and leaves both branches identical; release from the dashboard, `koi release` or Telegram `/release`. koi's own checkout should stay on `main`. koi never edits this file for you.

## Skills

A skill is a folder with a `SKILL.md` (front matter `name`, `description`) plus any data or scripts. koi gives each agent run only the skills assigned to its role, copied to `ctx/skills/<name>/` in the run (the agent's own HOME and config stay isolated, so nothing is read from your machine's `~/.claude`). The prompt lists them ("read SKILL.md on demand"); skill content is data and never changes koi's rules. Runs without skills are unchanged.

- Bundled skills ship in `src/koi/skills/`. Add your own in `~/.koi/config/skills/<name>/`; a user skill overrides a bundled one of the same name. Names match `[a-z0-9-]+`; symlinks must stay inside the folder.
- Assign by role with the setting `skills.roles` (machine-wide in `defaults:` or per project; a project's list for a role replaces the global one), e.g. `skills: {roles: {programmer: [my-skill]}}`.
- A workflow stage can set `skills: [names]`, which beats `skills.roles` (`skills: []` = none).
- Unknown skill names are a config error. One skill is assigned by default: `ui-ux-pro-max` (vendored from nextlevelbuilder/ui-ux-pro-max-skill v2.15.0, MIT; see `NOTICE`) goes to the `uiux` role. Clear it with `skills: {roles: {uiux: []}}`; assign it to another role the same way, e.g. `reviewer: [ui-ux-pro-max]`. Its search scripts are offline and standard-library only (run them with `python3 -E -s`, since `-I` hides the script's own folder).
- `koi skills` manages them from the terminal, without network access: `list` (source, roles that get each skill, `~tokens` = SKILL.md bytes / 4 and folder size; `--json`; `-p NAME` for a project's roles), `add PATH` (copies a local folder with a valid `SKILL.md` and a `description:` into `config/skills/`; `--force` replaces a user skill of the same name), `remove NAME` (your own skills only; refused while a role or stage still uses it), `assign ROLE NAME... [-p NAME]` (sets a role's list machine-wide or per project; `--clear` removes it). Per-run token cost is not measured here.
- **Skills section** (dashboard Settings tab, under the `skills` group): lists each skill with its source, description and `~tokens`, and shows each role's list as checkboxes. Machine-wide lists are edited at the top level, and a project's own list for a role replaces the machine-wide one (**use machine-wide list** drops it). Save writes one role at a time (`POST /api/skills/roles`, or `/api/projects/<n>/skills/roles` with `{role, skills}` or `{role, clear: true}`), with the page token, the same validation as `koi skills assign`, and comments kept. A name that no longer exists is shown as *not found* and can be unchecked. Adding or removing skill folders stays in the CLI. Its `GET` endpoints are `/api/skills` and `/api/projects/<n>/skills`.
- `koi doctor` has a `skills <role>` line per role: which skills it gets and whether each loads. A skill is broken when its folder is invalid, `SKILL.md` is unreadable, or a relative markdown link in `SKILL.md` points to a missing file or outside its folder. Broken skills are warnings, not failures.

## Commit credit

Every ticket records who asked for it as `requested_by: "Name <email>"` in its front matter. koi takes it from git's `user.name` / `user.email` in the project repo when you run `koi idea`/`goal`, use the dashboard or Telegram, or start a new project; children made from a plan inherit it. If git has no identity, nothing is stored (koi never invents an email). Tickets without the key still load. The helper `koi.coauthor` turns it into a valid `Co-authored-by: Name <email>` trailer (skipping koi's own `koi@localhost`, deduplicated by email). `koi show T-N` prints a `requested by: Name <email>` line when the ticket has one, and the dashboard ticket drawer shows the name with the email as a tooltip (the name is shown as plain text). koi has no issue mirror yet; when one is added it should show `requested_by` too.

`git.commit_identity` (`human-author` default, `koi-author`, `off`) decides who authors commits: `human-author` makes the requester the author (or `git.co_author`, or the repo's git user, when a ticket has none) with `Co-authored-by: koi <koi@localhost>`; `koi-author` keeps koi as author and credits the requester as co-author (the pre-0.3.3 behaviour); `off` adds no credit. It applies to agent commits (the container gets `GIT_AUTHOR_*` = the human, `GIT_COMMITTER_*` stay koi), merge commits, hotfix merges and merge-back. The `Release vX` commit is authored by the project human (the repo's git identity, i.e. whoever runs `koi release`) with koi and every requester of the released tickets as co-authors, once each. Without any git identity koi stays the author, nothing is invented. Old tickets without `requested_by` use the repo's git identity; history is never rewritten. The only emails that appear are from git config, settings, or `koi@localhost`. Helpers live in `coauthor.py`.

`git.co_author` is also the project's human, used when a ticket has no requester, and overrides the credit, machine-wide (`koi config set git.co_author "Ada <ada@example.com>"`) or per project (`-p NAME`). Use a GitHub noreply address such as `12345+user@users.noreply.github.com` to keep your real email out of commits; `off` adds no credit; unset (`null`) uses the requester. Invalid values are rejected. 

Every commit koi makes for a ticket (agent commits, leftovers, merge commits, conflict resolutions) ends with a blank line and `Co-authored-by: Name <email>`; a release commit lists every requester of the released tickets once. koi is always the committer (`koi <koi@localhost>`); who authors depends on `git.commit_identity`. It works through a `prepare-commit-msg` hook in each scratch workspace using `git interpret-trailers`; a failure there never blocks a commit, and an agent that commits with `--no-verify` skips it (koi's own commits still carry it).
