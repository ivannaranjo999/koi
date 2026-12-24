# At a glance: how koi looks

The look the owner approved on 2026-12-24 (T-485). The words and bars are in `src/koi/glance.py` (T-486). `koi show` and `koi why` (T-488) and `koi status`, `koi ls` and `koi usage` (T-487) look like this; later tickets build the rest from this page.
A person must see in 5 seconds: what runs, what waits for what, how much usage is left, whether koi needs them.

## Rules

1. Status = symbol + word + number. Numbers, bars and short words first; sentences only where someone asks why.
2. At most about 8 words per cell (ticket titles are cut with `...`).
3. One reason in one place. Never the same sentence twice on a screen.
4. A setting's name appears only in the detail (`koi why`, a closed "why").
5. Meaning is never carried by colour or a symbol alone: the word is always there.
6. A bar always has its number.
7. Order on every screen (a screen leaves out what it lacks): the count of what needs you in the header, problems,
   usage, running, the tickets that need you, waiting.
8. Symbols only on a UTF-8 terminal. A pipe, a non-UTF-8 locale or `TERM=dumb` gets ASCII.
   `--json` output and exit codes do not change.

## Symbols

| meaning | UTF-8 | ASCII | word |
|---|---|---|---|
| koi runs | `●` | `*` | running |
| koi stopped or paused | `‖` | `=` | stopped, paused |
| needs a person | `!` | `!` | you |
| failed | `✗` | `x` | failed |
| fine / done | `✓` | `+` | ok, done |
| running now | `▸` | `>` | running |
| waits | `·` | `.` | the reason word |
| agent slot busy / free | `■` / `□` | `#` / `-` | after it: `1/2` |
| cut title | `...` | `...` | |

## The bar

- 20 cells: full `█`, empty `░`. The mark `|` is inserted between two cells, so it hides no usage: 21 characters.
- ASCII: full `#`, empty `-`, mark `|`, in brackets: `[###|####-------------]`.
- Full cells = `floor(used / 5 + 0.5)`; at least 1 when used > 0, at most 19 when used < 100.
- Mark after `floor(passed / 5 + 0.5)` cells (0 = before the first, 20 = after the last).
- `used` and `passed` are clamped to 0..100. The number beside the bar is rounded to a whole percent.
- Passed time unknown: no mark, one space after the bar (columns stay aligned), pace column `?`.
- At 0%: all empty. At 100%: all full. The mark stays in both.
- Pace = used minus passed, always signed: `+23`, `-11`, `0`.

```text
session  ███|████░░░░░░░░░░░░░   36%   used 36, passed 13
week     █░░|░░░░░░░░░░░░░░░░░    3%   used 3, passed 14
empty    |░░░░░░░░░░░░░░░░░░░░    0%   passed 0
full     ██████████|██████████  100%   passed 50
unknown  ███████░░░░░░░░░░░░░    36%   passed unknown
```

## Words

Window words: `ok` (full speed), `slow` (fewer agents), `stop` (no new agent). Unreadable usage: `?`.

Waiting reasons (codes of `queue.py`). A ticket id replaces the word when one ticket is the cause.

| code | word | code | word |
|---|---|---|---|
| `paused` | paused | `check_running` | checking |
| `docker_gate` | no docker | `check_slot` | check queue |
| `usage_gate` | usage | `check_waiting` | check queue |
| `tool_gate` | tool budget | `check_retry` | check retry |
| `agents_total` | agents busy | `check_lane` | same files |
| `no_slot` | agents busy | `no_role` | no agent |
| `usage_slow` | usage | `merge_lane` | merge queue |
| `mcp_wait` | MCP | `merge_check` | verifying |
| `start_retry` | retry | `parked_resolver` | resolver |
| `role_limit` | role limit | `ships_with` | `T-461` |
| `resolver_reserved` | resolver | `approval` | you: OK |
| `wip_full` | merge queue | `auto_merge_off` | you: merge |
| `depends_on` | `T-461` | `merge_retry` | merge retry |
| `plan_ahead` | planned enough | `no_branch` | no branch |
| `same_files` | same files | `release_wait` | release |
| `pingpong` | same files | `release_failed` | release failed |
| `image_rebuild` | image build | `release_merge_in_flight` | merging |
| `ticket_budget` | budget | `status:<status>` | you |

Two merge queue stages have no queue code and have their own word:

| merge queue stage | word |
|---|---|
| landing | landing |
| merging | merging |

Work without AI says what it is, `no AI` and how long it takes (T-272): `▸ full tests · no AI · 4 min`, under 100 columns
`▸ full tests`. The words are in [queue.md](queue.md#what-runs-now-t-441).

Tags of the board cards (T-272) put `waiting` before the word: `waiting · T-461`, `waiting for you: merge`. Three differ:
`no_slot` and `agents_total` say `waiting for a free slot`, `usage_slow` says `waiting · paced`, and a check or merge that
waits for a free worker (`check_running`, `merge_check`) says `waiting · check queue` or `waiting · merge queue`.

Speed causes (`speed.py`); a held limit uses its code's word above.

| cause | word | cause | word |
|---|---|---|---|
| `week_pace` | week pace | `same_file_cap` | same files |
| `session_pace` | session pace | `no_work` | no work |
| `usage_line` | usage line | `full` | full speed |
| `unknown_usage` | usage ? | `held` | waiting |
| `api_cap` | spend cap | `usage_pause` | usage |
| `paused` | paused | | |

## Terminal

Columns that do not fit are dropped from the right (cost, kind, priority) before a title is cut below 20
characters. Under 80 columns, use the 80-column layout and cut the title further.

### koi status

```text w80
koi shop  ● running   agents ■□ 1/2   needs you 3

✗ deploy production  failed  502
! disk  91% full

session  ███|████░░░░░░░░░░░░░  36%  +23  slow   resets 02:59
week     █░░|░░░░░░░░░░░░░░░░░   3%  -11  ok     resets Tue

NOW    T-034  Knowledge sources: agents read...  review         ▸ running
YOU    T-054  Weekly job that updates the ag...  blocks T-023   ! answer
NEXT   T-035  Keep the dashboard usable on a...  review         · usage
       T-023  Keep the dashboard usable on a...  planned        · T-034

open 60: backlog 14 · planned 16 · building 3 · review 9
         testing 5 · merging 6 · you 3 · paused 4
```

```text w120
koi shop  ● running   agents ■□ 1/2   needs you 3

✗ deploy production  failed  health check 502
! disk  91% full

session  ███|████░░░░░░░░░░░░░  36%  +23  slow   resets 02:59
week     █░░|░░░░░░░░░░░░░░░░░   3%  -11  ok     resets Tue

        ID     TITLE                                                            STAGE           NOW
NOW     T-034  Knowledge sources: agents read an Obsidian vault first           review          ▸ running reviewer
YOU     T-054  Weekly job that updates the agent CLIs in the image              blocks T-023    ! answer
        T-056  Explain why koi runs fewer agents than it may                    blocks itself   ! answer
        T-055  Count MCP server usage per role and show it in the dashboard     blocks nothing  ! add deploy key
NEXT    T-035  Keep the dashboard usable on a phone screen at 390 pixels        review          · usage
        T-023  Keep the dashboard usable on a phone screen at 390 pixels        planned         · T-034

open 60: backlog 14 · planned 16 · building 3 · review 9 · testing 5 · merging 6 · you 3 · paused 4
```

`YOU` shows at most 3 rows, then `+N more: koi todo`. What blocks most comes first; in place of a stage each row says
what it blocks: `blocks T-023 +2` (other tickets or split parents), `blocks release +1` (the next release and one
more), `blocks itself` or `blocks nothing` (T-188). A line without items is left out.

### koi ls

```text w80
ID     P  STAGE     NOW           TITLE
T-055  1  -         ! you         Count MCP server usage per role and show it...
T-049  1  merge     ▸ verifying   Run deploys and health checks on the host a...
T-052  1  merge     · merge queue Show the merge queue with the reason each t...
T-034  1  review    ▸ running     Knowledge sources: agents read an Obsidian ...
T-037  1  review    · next 3      Run deploys and health checks on the host a...
T-016  1  planned   · usage       Show the merge queue with the reason each t...
T-025  1  planned   · same files  Run deploys and health checks on the host a...
T-023  2  planned   · T-034       Keep the dashboard usable on a phone screen...
T-043  1  testing   · role limit  Count MCP server usage per role and show it...
```

```text w120
ID     P  KIND     STAGE     NOW            COST  TITLE
T-055  1  feature  -         ! you             -  Count MCP server usage per role and show it in the dashboard
T-049  1  feature  merge     ▸ verifying   $1.20  Run deploys and health checks on the host after every release
T-052  1  feature  merge     · merge queue $0.90  Show the merge queue with the reason each ticket waits
T-034  1  feature  review    ▸ running     $0.40  Knowledge sources: agents read an Obsidian vault first
T-037  1  feature  review    · next 3      $0.40  Run deploys and health checks on the host after every release
T-016  1  feature  planned   · usage           -  Show the merge queue with the reason each ticket waits
T-025  1  bug      planned   · same files      -  Run deploys and health checks on the host after every release
T-023  2  feature  planned   · T-034           -  Keep the dashboard usable on a phone screen at 390 pixels
T-043  1  feature  testing   · role limit      -  Count MCP server usage per role and show it in the dashboard
```

### koi ls --queue

```text w80
agents ■□ 1/2  slow: session pace

RUNNING   T-034  reviewer  opus   4m
MERGING   T-049 ▸ verifying, then T-050 T-051 T-052 T-053 T-048
NEXT      1 T-035   2 T-036   3 T-037   4 T-038   5 T-039

WAITS FOR      N  TICKETS
usage          8  T-015 T-016 T-017 T-018 T-019 T-020 T-021 T-022
role limit     3  T-043 T-044 T-045
you            3  T-054 T-055 T-056
T-034          2  T-023 T-024
same files     2  T-025 T-026
```

```text w120
agents ■□ 1/2  slow: session pace

        ID     ROLE      MODEL  FOR  TITLE
RUNNING T-034  reviewer  opus    4m  Knowledge sources: agents read an Obsidian vault first
MERGING  T-049 ▸ verifying, then T-050 T-051 T-052 T-053 T-048
NEXT    1 T-035   2 T-036   3 T-037   4 T-038   5 T-039

WAITS FOR      N  TICKETS                                             STARTS WHEN
usage          8  T-015 T-016 T-017 T-018 T-019 T-020 T-021 T-022     session catches up
role limit     3  T-043 T-044 T-045                                   a tester is free
you            3  T-054 T-055 T-056                                   you answer
T-034          2  T-023 T-024                                         T-034 is done
same files     2  T-025 T-026                                         those tickets merge
```

The global reason stands once, in the first line (`slow: session pace`, `paused: by you`, `paused: week pace, until
19:00`); the tickets it holds are then the row `held`. Sections without rows are left out. Every ticket id is shown:
long lists wrap inside their column. `STARTS WHEN` is only in the wide layout.

### koi show

A card only: title, stage line (`✓` passed, `▸` now, plain = still ahead), why it waits, cost, next step.
The goal, runs and handoff follow with `--full`. Stage words: plan, build, review, test, your OK, merge; a
custom stage uses its own title. Stages where nothing happens (`planned`) count as the one they lead to.

```text w80
T-023  Keep the dashboard usable on a phone screen at 390 pixels

✓ plan   ▸ build   review   test   merge
waits    T-034 (review ▸ running)
cost     $0.00   0 runs
next     starts by itself when T-034 is done
```

```text w120
T-023  Keep the dashboard usable on a phone screen at 390 pixels          P2 feature, normal risk

✓ plan     ▸ build     review     test     merge
waits      T-034  Knowledge sources: agents read an Obsidian vault first  (review ▸ running)
cost       $0.00   0 runs
next       starts by itself when T-034 is done
```

### koi why

The one place for the sentence, the numbers and the setting.

```text w80
T-016  · usage

session  ███|████░░░░░░░░░░░░░  36%  +23  slow
1 of 2 agents until the session catches up.
setting  billing.pace
```

```text w120
T-016  · usage

session  ███|████░░░░░░░░░░░░░  36%  +23  slow   resets 02:59
Session usage is ahead of the time passed, so koi runs 1 of 2 agents until it catches up.
setting  billing.pace (even)    change: koi config set billing.pace burst
```

### koi usage

```text w80
         USED                        PACE  NOW    RESETS
session  ███|████░░░░░░░░░░░░░  36%   +23  slow   02:59
week     █░░|░░░░░░░░░░░░░░░░░   3%   -11  ok     Tue
| = time passed
```

```text w120
         USED                        PASSED  PACE  NOW    AGENTS  RESETS
session  ███|████░░░░░░░░░░░░░  36%     13%   +23  slow   1 of 2  today 02:59
week     █░░|░░░░░░░░░░░░░░░░░   3%     14%   -11  ok     2 of 2  Tue 23:07
| = time passed
```

### koi config ls

Changed settings first; defaults are counted, `-a` lists them.

```text w80
SETTING                  VALUE     DEFAULT
limits.max_bounces       5         3
62 more at default: koi config ls -a
```

```text w120
SETTING                  VALUE     DEFAULT   WHERE     WHAT
limits.max_bounces       5         3         project   times a ticket may go back
62 more at default: koi config ls -a
```

### koi models

```text w80
MODEL    OK                          RUNS
opus     ██████████████████░░   90%     9
sonnet   ████████████████░░░░   79%    14
haiku    █████████████░░░░░░░   67%     6
```

```text w120
ROLE        PICKS    OK                          RUNS  AVG COST
programmer  opus     ██████████████████░░  100%     3     $0.36
reviewer    sonnet   ████████████████░░░░   80%     5     $0.61
tester      sonnet   ████████████░░░░░░░░   60%     5     $0.75
```

A score bar has no mark. Reason per pick: `koi models -a`.

### koi doctor

Problems first (failures, then warnings), each with its fix on a line of its own, never wrapped or cut, so a command
can be copied. Passing checks collapse to one line; `koi doctor -a` (`--all`) lists them. A summary line follows.

```text w80
✗ fail  docker    not reachable
        fix: install/start Docker and make sure your user can run `docker info`
! warn  telegram  half configured
        fix: set TELEGRAM_BOT_TOKEN
✓ ok    12 ok: repo, base branch ... (koi doctor -a lists them)
```

### koi job ls

The long text (reason, setting, result, error) is in `koi job show NAME`. `WHAT` is the job, or the start of the error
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

## Dashboard

Same words, symbols and bars. Scope: Speed panel, pause line, health alerts, Queue tab. A bar is a
graphic there (same rounding rules not needed: exact percent width), with the mark as a 2px line and the
number as text. Each bar has a text label for screen readers: `session: 36% used, 13% of time passed, slow`.

| part | shows first | behind a closed "why" |
|---|---|---|
| Top-bar pill | `■□ 1/2 · session pace` | (opens the panel) |
| Speed panel | agents `1/2` + word; one row per window: name, bar, used, pace, word, reset | the sentence, passed %, bands, settings with their command |
| Pause line | `‖ paused · by you` or `‖ paused · usage · until 02:59` | what still runs, how to resume |
| Health alerts | one row each: symbol, name, fact (`✗ deploy production · 502`) | full text and the fix |
| Queue tab | counts, running, then `waits for` groups: word + count + ids | each ticket's sentence and setting |

"why" is a native `<details>`: closed by default, keyboard operable. On a phone (under 500px) each window
takes two lines (name and numbers, then the bar) and nothing scrolls sideways.

## Telegram

Fact first, then the number, one line each (at most 60 characters). A second line, after `→`, only for what to do.
The words are in `src/koi/push_text.py` (T-493); the event log keeps the whole sentence. A question is never cut. The
title follows only where the person decides about the work (approval, ready to merge). With several projects the first
line ends with the project's name, except for messages about the machine or the account.

| kind | example |
|---|---|
| needs you | `! T-055 needs you: add deploy key` |
| question | `! T-054 asks: which server?`, then `→ /retry T-054 your answer` |
| approval | `! T-461 waits for your OK · Knowledge sources`, then the checklist and both commands |
| ready to merge | `! T-461 ready to merge · Knowledge sources`, then the link |
| merged | `✓ T-049 merged · $1.20` |
| failed ticket | `✗ T-052 failed · 2 attempts · exit code 1`, then `→ /retry T-052` |
| release | `✓ release v0.10.52 · 6 tickets` |
| release failed | `✗ release failed · tests, exit 1` |
| deploy | `✓ deploy production · c14eff0` |
| deploy failed | `✗ deploy production failed · exit code 1`, then the command to try again |
| job failed | `✗ job tool_update failed · npm: no answer` |
| paused | `‖ paused · session 90% · until 02:59` (a day away or more: `until Tue 19:00`) |
| resumed | `● running · session 3%, week 40%` |
| speed | `■□ 1/2 · session pace · 36%, +23` |
| health | `! disk 91% full` |

Digest (the only message with more lines):

```text w80
koi shop  ● 1/2   needs you 3
done 4 · failed 0 · $3.10
session 36% slow · week 3% ok
! T-054 T-055 T-056
```
