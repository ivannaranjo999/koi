# Tickets

What a ticket is, how to look at one, and how to steer, close or drop it. How koi works on tickets: [workflow.md](workflow.md). Every command: [cli.md](cli.md).

## Id and kind

- **Id:** `T-` and a plain number: `T-1`, `T-14233`. koi versions up to v0.13.5 filled small numbers with zeros (`T-007`). Those tickets keep that id, because their branches, commits and runs carry it. Both are found by number: `7`, `t7`, `T-7` and `T-007` mean the same ticket.
- **Kind:** `kind: feature | bug | chore` in the front matter (missing or unknown reads as `feature`). You mark a bug with `koi idea --bug`, `koi set T-3 kind=bug` or in the dashboard; it is released on its own as a hotfix. The builder classifies each new ticket (`bug` only for fixes of existing misbehaviour), but never downgrades your `bug`. Split parts without their own kind inherit the parent's.

## Give koi work

`koi idea "Dark mode"` files an idea; the builder takes it from there. `--ready [--role R]` says the ticket is already planned: it is built and never split. `--hotfix` puts it in the [hotfix lane](merging.md#hotfix-lane). `koi idea -h` has the rest.

## Look at a ticket

- `koi get tickets` lists the open ones, closest to done first. NOW is one short word or the ticket it waits for. Filters combine, and `-s` and `-P` take several values (`-s testing,review`); `-a` adds done and dropped ones. `-o json` has every field, with the whole sentence in `note`. `--queue` is the grouped [queue](queue.md) view, with the place of each ticket in the merge queue.
- `koi get T-3` is a [short card](glance.md#koi-get-t-3): stages, why it waits, cost, and the next step. `proof missing` or `broken` appears only when the proof of the last coding round is not there.
- `koi describe T-3` starts with why it waits, in full: the sentence, when it ends, the setting that changes it, or what you are asked. Then come the ticket, files shared with other tickets, the latest handoff, the latest decisions (`-n`), its runs, and:
  - **TIME:** the steps in order (runs, merges, and `waiting` where nothing ran for a minute or more) with their sums. `working` counts steps that overlap once, a running step counts up to now, and `-` means the time was not stored. koi does not store why a past wait happened, so it does not say.
  - **Proof:** the files of the newest 3 runs that left proof, `No proof: <reason>` when the latest coding round gave a reason instead, or `Proof: none yet`.
- `koi logs T-3` or `koi logs RUN` tells what an agent did, in plain sentences, also while it runs and until koi deletes [the run's folder](storage.md#how-long-run-folders-stay): its words, its steps and what it thought before them (Claude gives a summary of its thinking); `!` marks what went wrong. `--full` prints every thought in full, `--raw` every tool call as the agent sent it.
- `koi logs --events [T-3]` prints every event koi recorded, also the internal ones `koi status` leaves out. A pacing or budget message that only changes its numbers, and the summary of skipped ideas, come at most once an hour.

## Change a ticket

`koi set T-3 priority=1 kind=bug title="Shorter"` checks every pair first: one wrong pair changes nothing. The priority changes only while the ticket is backlog or planned. `status=` moves it to any stage, also one of your own. `without=T-1` takes T-1 out of what the ticket waits for and merges with.

### The text of a ticket

- **Add a note:** `koi set T-3 note="also on phones"` writes one `human note:` line in the log and changes nothing else: same status, no restart. It works on every open ticket and with other pairs (`koi set T-3 priority=2 note="…"`). The next agent run reads it; an agent that is working now does not, and koi says so.
- **Print the description:** `koi get T-3 --description` prints only the text, without the fields above it and without the log.
- **Replace it:** `koi get T-3 --description > text.md`, change the file, `koi set T-3 --from text.md` (`-` = standard input). `koi edit ticket T-3` does the same in your editor (`$VISUAL`, `$EDITOR`).
- **When:** only while the ticket is backlog or planned and no agent has worked on it. After that koi refuses; add a note.
- **Nothing is lost:** the log, the decisions and the fields stay, as does the `## Investigation` section koi writes. One log line names the file with the old text (`old-texts/T-3/` in the project's board folder). The new text cannot have a `## Log` section of its own, and the `idea-id:` lines of a ticket koi filed stay.

`koi retry T-3 [--to STAGE] [--note "…"]` sends a ticket back to work, usually after Needs you; to a question, answer with `koi answer`. `koi pause` and `koi resume` without a ticket are for the whole project: no new runs start and the running ones finish. `koi resume --force` also ends a usage or budget pause: koi then checks the real Claude usage and pauses again only when it is still too high.

### A ticket that comes back with work

A ticket whose builder already committed on its branch does not look as if it started again. After an answer, `koi retry`, `koi resume T-3`, a re-plan or a wait for a tool it shows in **Building** with a note such as "answered, waits for an agent", on the board, in the ticket view and in `koi get tickets`, `koi status` and `koi describe`. The answer says so too: "T-3: answer saved, the work so far is kept, the builder goes on with it".

The note goes when the next run starts. A run that failed or was cut off and that koi starts again by itself leaves its ticket in Building as before, without such a note.

Only what is shown changes. The ticket's status stays Ideas or Ready (also in `-o json`), so its place in the queue, the limits and the next run are as for any ticket there. A ticket without commits goes back to Ideas or Ready, `koi retry --to STAGE` goes exactly where you say, and a workflow without a Building stage shows the ticket where it is. Work that koi saved before this version is not noted, so such a ticket shows where its status says.

## Closing or pausing a ticket

When you close a ticket (`koi set T-3 status=done`), pause it (`koi pause T-3`) or move it to
another status koi does not work on (e.g. `needs_human`), the running koi stops what works on that ticket within a
tick or two: its agent (any AI tool, any runner), its command stage and its merge tests. The same
holds for the dashboard and kAI. The answer says so when something was running.

- The work so far is committed to the ticket's branch, its cost is recorded, and no failed attempt counts.
- The run's outcome, the ticket's log and the notification say why: `stopped: the ticket was closed`.
- `koi resume T-3` goes on from the saved branch. When you resume before koi stopped the agent, that run simply goes on
  and the ticket returns to where it was: Building when it is being built. A closed ticket does not start again by itself.
- A run that ends by itself at that moment keeps its result, but no next stage starts.
- Only your decision stops a run, never a status koi sets itself. When koi is not running, only the status changes.

## Dropping a ticket

`koi delete T-3 --reason "nobody needs it"` says that a ticket will not be done. Use it instead of `koi set T-3 status=done`, which looks as if it was built, and instead of `pause`, which keeps it on the board. In a terminal koi asks for a missing reason; without one it fails. `--dry-run` shows what would be dropped, with its parts and who depends on it, and changes nothing.

- What works on the ticket stops first, as [above](#closing-or-pausing-a-ticket).
- The ticket leaves `koi get tickets` and `koi status`, moves to the Done column of the board with the tag `dropped` and its reason, and is not in release notes, done counts or the cost per ticket. Its file, log, runs and cost stay. Find it with `koi get tickets -s dropped`.
- Its branch becomes the tag `dropped/T-3` in your local repository, then koi deletes the branch, also on the remote when `git.push` is on. The tag is not pushed. `git branch NAME dropped/T-3` brings the work back.
- A split ticket: koi asks whether to drop its open parts too. Without a terminal say `--parts` or `--no-parts`. When every part was dropped, the parent is dropped as well; when some were done, it is done.
- Tickets that name it in `depends_on` or `ships_with` would wait forever, so they show in Needs you as `depends on dropped T-3`. Go on without it (`koi set T-5 without=T-3`), put it back, or drop that ticket too.
- An idea koi filed itself (`koi-autogenerated`) is not filed again after you dropped it.
- A ticket that is done or merged cannot be dropped.

`koi set T-3 status=backlog` puts it back in Ideas, where it starts fresh; a split ticket whose parts were not all dropped goes back to Split. It is the only way back: `retry`, `resume`, `pause` and every other `koi set` refuse a dropped ticket and change nothing.

## What waits for you: `koi get todo`

One table per kind. What holds other work comes first, then what holds only its own ticket, then what blocks nothing. The BLOCKS column says which:

- `T-166, parent T-145`: open tickets that cannot finish before this one, directly or through another ticket (`depends_on`, `ships_with`), and split ideas that stay open;
- `the next release`: koi's last release check waits for this ticket or for one behind it. Never said with `git.release: manual`, where you decide;
- `this ticket`: only the ticket itself waits;
- `nothing`: no work waits for it. `-v` says why, for example *koi goes on with the default*.

The kinds:

- approval gates (`G1`), see [approval gates](workflow.md#approval-gates);
- held tickets: every ticket in Needs you (`needs_human`), with the reason and the command that lets it go on;
- tickets that depend on a [dropped](#dropping-a-ticket) one, with the command that lets them go on without it;
- actions for a person (`A1`), and the rows `DEPLOY` (a failed deploy), `TOOLS` (a failed update of the agent tools), `IMAGE` ([language versions](getting-started-versions.md) the agent image lacks), `PROJECT-TOOLS` ([tools the project declares](project-tools.md) or [an agent asks for](roles.md#tools-an-agent-misses) that wait for your yes), `DATA` (data for agents), `TESTS` ([tests on GitHub](merging.md#tests-on-github) that keep failing) and `RULES` (a [house rule](roles.md#house-rules) an agent proposes).

The command for a held ticket depends on the reason. It is `koi answer T-3 "your answer"` when an agent asked something and `koi retry T-3` after a failure (`koi answer T-3 "…"` retries with a note). When a retry alone would stop at the same point, the command also removes the cause, for example `koi set config billing.per_ticket_usd 13 && koi retry T-3` for a used-up ticket budget. A ticket held only by its own blocking action shows as that `A1`, not twice; tickets that wait for a tool show as the row of the tool. Answered, closed and paused tickets leave the list; a done ticket keeps its open actions, and a paused one its approval gate.

`-v` prints each item in full, with one line on what to do. `-o json` prints one list of `{kind, ticket, id, title, text, command, waits, blocks, blocks_tickets, blocks_release, todo, since, why, how}`; `kind` is `gate`, `hold`, `dropped`, `action`, `deploy`, `tools`, `image`, `project_tools`, `data`, `fetch`, `tests` or `rule`, and `waits` says whether work is held, `blocks` is the sentence above and `todo` what to do.

`koi status`, `koi get digest` and the dashboard's Needs you show the same items with the same count. `koi status` says it in short in its YOU rows (`blocks T-166 +1`, `blocks release +1`, `blocks itself`, `blocks nothing`); failed deploys, data fetches, tool updates and tests on GitHub stand there as problems and block nothing. The digest lists the first three, then how many more there are.

`koi approve T-3 A1` marks an action done; when it asks for a setting, koi shows it, asks and writes it first. `koi delete todo T-3 A1` only takes it off the list: use it when you changed the setting yourself. Without an item id `approve` works only when exactly one thing on the ticket waits; otherwise it lists them and changes nothing. A gate that is already decided or has an older id changes nothing (exit 1). For the rows `DATA` see [data](data.md#choosing-later-koi-get-todo), for `RULES` [house rules](roles.md#house-rules), for `PROJECT-TOOLS` [project tools](project-tools.md).

## Tickets edited by hand

koi repairs an unquoted single-line value that contains `: ` (it keeps the text), but quoting a title with `: ` or `#` is still best. A `T-*.md` file is broken when its header does not parse, it has no header or no `id`, the `id` does not match the file name, or another file already has the same ticket number (koi keeps using the first readable one by name). A broken file is never a card: it is shown as `broken: <file>, line X: <error>` with its fix in `koi status` and a red dashboard banner, is skipped by koi (one notification) and still keeps its number (new IDs come from file names, `handoffs/` and `.next_id`, never from headers). Fix the file; `koi doctor` re-checks.
