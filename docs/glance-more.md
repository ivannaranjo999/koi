# At a glance: status, doctor, jobs and dashboard

The rules, symbols, bar and words are in [glance.md](glance.md).

## koi status

`koi status` shows, in this order:

- the state in the words of the dashboard's button (`2 agents working`, `1 of 2 agents · week pace`, `Paused until 11:48 · week pace`, `Stopped`), counting the AI agents of all projects (the same list as `NOW`), and how many items wait for you. Work without AI that uses a slot is named: `1 of 2 agents · 1 check`. `koi get tickets --queue` has the numbers and the setting. `koi get digest` starts with the same line;
- problems, each with its command: broken ticket files, failed deploys, tool updates and data fetches, failing tests on GitHub, health alerts;
- usage bars, as in `koi get usage`. With API billing: the money of today and this month against its caps. `usage unknown` = koi has no reading yet;
- `NOW` what runs (work without AI by name: `merge tests · no AI · 4 min`, short under 100 columns), `YOU` the first 3 items of `koi get todo`, `NEXT` the first tickets in the queue, then one ticket per reason to wait. `! looping` or `! no output` after a running ticket: [its agent may be stuck](glance.md#words);
- `SPLIT` one line per split idea with work left, closest to finished first: `2 of 3 done`, and `! you: T-75` when a part waits for you (`! you: T-75 +1`: one more does);
- the open tickets by stage, and `RECENT`: runs that started, ended or failed, merges, releases, deploys, pauses and what needed you. Repeats are one line (`paused x3`).

With several projects (outside a project's folder) state, usage and the reason stand once at the top, then one block per project.

A ticket waits for one word (`usage`, `tool budget`, `same files`, `merge queue`), a ticket id (`T-034`) or you (`! you`). `koi get T-3` and `koi describe T-3` say more.

## koi doctor

Problems first (failures, then warnings), each with its fix on a line of its own, never wrapped or cut, so a command
can be copied. Passing checks collapse to one line; `koi doctor -a` (`--all`) lists them. A summary line follows, then finished tickets
whose commits were never merged, each with the command that shows them.

```text w80
✗ fail  docker    not reachable
        fix: install/start Docker and make sure your user can run `docker info`
! warn  usage  not readable
        fix: run claude and log in
✓ ok    12 ok: repo, base branch ... (koi doctor -a lists them)
```

## koi get jobs

The long text (reason, setting, result, error) is in `koi describe job NAME`. `WHAT` is the job, or the start of the error
of a failed one.

```text w80
JOB          NOW       LAST    NEXT
deploy-prod  ✗ failed  2m ago  by hand
selfcheck    ✓ ok      1h ago  in 5h
tool_update  ✓ ok      3d ago  in 4d
```

```text w120
JOB          NOW       LAST    NEXT     TOOK  WHAT
deploy-prod  ✗ failed  2m ago  by hand   40s  health check 502
selfcheck    ✓ ok      1h ago  in 5h     12s  checks the setup
tool_update  ✓ ok      3d ago  in 4d      6m  newest agent CLIs
```

## What koi does now

One headline (`glance.headline`) for the dashboard's button, its Speed box and `koi status`:

| state | words |
|---|---|
| full speed | `2 agents working`, `1 agent working` |
| slowed | `1 of 2 agents · week pace` |
| paused by a limit | `Paused until 11:48 · week pace` |
| paused by you | `Paused by you · 1 still running` |
| nothing to do | `No work` |
| agents held back | `Waiting` |
| koi is stopped | `Stopped · koi up -d` (the terminal says `start it: koi up -d` on the next line) |

A day is named only when it is not today. Without symbols the `·` is a comma.

## Dashboard

Same words, symbols and bars. Scope: Summary, Speed box, health alerts, Queue tab. A bar is a
graphic there (same rounding rules not needed: exact percent width), with the mark as a 2px line and the
number as text. Each bar has a text label for screen readers: `session: 36% used, even pace 13%, slow`.

| part | shows first | behind a closed "why" |
|---|---|---|
| Top-bar button | `● 1 of 2 agents · week pace` (`glance.headline`, the words of `koi status`) | (opens the Speed box) |
| Speed box | the button's words, `busy:` line, one row per window: name, bar, used, pace, word, reset | the sentence, time passed, even pace, bands as they are now, settings with their command |
| Health alerts | one row each: symbol, name, fact (`✗ deploy production · 502`) | full text and the fix |
| Queue tab | counts, running, then `waits for` groups: word + count + ids | each ticket's sentence and setting |

A usage bar has a line where koi stops (your reserve) and a line for the even pace. Summary and the Speed box draw the same bar (`usageTrack` in `glance.js`) and take its words from one function,
`usageWords`; a line koi cannot know is left out. The states have no new words.

"why" is a native `<details>`: closed by default, keyboard operable. On a phone (under 500px) each window
takes two lines (name and numbers, then the bar) and nothing scrolls sideways.

## The usage table

The table of usage windows (Speed box under **why**; `koi get usage` while a window holds koi) has the column **koi starts again**: when a
window that holds koi lets it go on (waiting for the pace to catch up: that time; at the stop line: the reset; unknown
reset: `unknown`), and `-` for a window that does not hold it. No sentence repeats the table. One stands above it only
for what it cannot show: paused by you, API budget, files in use, usage unknown, a tool's own limit, no window details,
or a pause (after a refused run) that ends at another time than the table says. A second cause of that kind gets its own
sentence. While koi is stopped, the box says how to start it.

## koi get usage

```text w80
         USED                        PACE  NOW    RESETS
session  ███|████░░░░░░░░░░░░░  36%   +23  slow   02:59
week     █░░|░░░░░░░░░░░░░░░░░   3%   -11  ok     Tue
| = even pace, ends at your stop line

setting  billing.reserve_for_me (0.3)
         billing.pace (even)
change   koi set config KEY VALUE
```

While koi is paused or slowed down, one line above the table says why (`Paused until 14:10 · week pace`,
`1 of 2 agents · session pace`). While a window holds koi, the table also says when koi starts again:

```text w80
Paused until 14:10 · week pace

      USED                        PACE  NOW    STARTS AGAIN  RESETS
week  ██████|██████░░░░░░░░  60%   +30  stop   14:10             Tue
| = even pace, ends at your stop line
```

```text w120
         USED                        TARGET  PACE  NOW    AGENTS  RESETS
session  ███|████░░░░░░░░░░░░░  36%     13%   +23  slow   1 of 2  today 02:59
week     █░░|░░░░░░░░░░░░░░░░░   3%     14%   -11  ok     2 of 2  Tue 23:07
| = even pace, ends at your stop line
```
