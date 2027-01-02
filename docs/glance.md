# At a glance: how koi looks

The look the owner approved on 2026-12-24 (T-485). The words and bars are in `src/koi/glance.py` (T-486). `koi get T-3` and `koi describe T-3` (T-488) and `koi status`, `koi get tickets` and `koi get usage` (T-487) look like this; later tickets build the rest from this page.
What each row of `koi status` means, `koi doctor`, `koi get jobs`, and the dashboard: [glance-more.md](glance-more.md).
A person must see in 5 seconds: what runs, what waits for what, how much usage is left, whether koi needs them.

## Rules

1. Status = symbol + word + number. Numbers, bars and short words first; sentences only where someone asks why.
2. At most about 8 words per cell (ticket titles are cut with `...`).
3. One reason in one place. Never the same sentence twice on a screen.
4. A setting's name appears only in the detail (`koi describe`, a closed "why") and under the table of `koi get usage`.
5. Meaning is never carried by colour or a symbol alone: the word is always there.
6. A bar always has its number.
7. Order on every screen (a screen leaves out what it lacks): the count of what needs you in the header, problems,
   usage, running, the tickets that need you, waiting.
8. Symbols only on a UTF-8 terminal. A pipe, a non-UTF-8 locale or `TERM=dumb` gets ASCII.
   JSON output and exit codes do not change.

## Symbols

| meaning | UTF-8 | ASCII | word |
|---|---|---|---|
| koi itself | `●` | `*` | its state in [words](glance-more.md#what-koi-does-now) |
| needs a person | `!` | `!` | you |
| failed | `✗` | `x` | failed |
| fine / done | `✓` | `+` | ok, done |
| running now | `▸` | `>` | running |
| waits | `·` | `.` | the reason word |
| cut title | `...` | `...` | |

## The bar

- 20 cells: full `█`, empty `░`. The mark `|` is inserted between two cells, so it hides no usage: 21 characters.
- ASCII: full `#`, empty `-`, mark `|`, in brackets: `[###|####-------------]`.
- Full cells = `floor(used / 5 + 0.5)`; at least 1 when used > 0, at most 19 when used < 100.
- Mark after `floor(target / 5 + 0.5)` cells (0 = before the first, 20 = after the last).
- `used` and `target` are clamped to 0..100. The number beside the bar is rounded to a whole percent.
- The target is the even pace: share of the window passed × koi's stop line (`1 - billing.reserve_for_me`). With 30% kept for you, half of the week passed = 35%.
- Time passed unknown: no mark, one space after the bar (columns stay aligned), pace column `?`.
- At 0%: all empty. At 100%: all full. The mark stays in both.
- Pace = used minus target, always signed: `+23`, `-11`, `0`.

```text
session  ███|████░░░░░░░░░░░░░   36%   used 36, target 13
week     █░░|░░░░░░░░░░░░░░░░░    3%   used 3, target 14
empty    |░░░░░░░░░░░░░░░░░░░░    0%   target 0
full     ██████████|██████████  100%   target 50
unknown  ███████░░░░░░░░░░░░░    36%   target unknown
```

## Words

Window words: `ok` (full speed), `slow` (fewer agents), `stop` (no new agent). Unreadable usage: `?`.

A running agent that may be stuck (T-523) has `!` and a word after it: `▸ running ! looping`. With several signs the first here counts: `no output +1`.

| sign | word |
|---|---|
| `no_output` | no output |
| `same_command` | looping |
| `errors` | many errors |
| `blocked` | refused |
| `no_change` | no change |

A ticket that came back with work (T-658) says `answered`, `resumed`, `sent back` or `back with the builder` where it would say `next N` or nothing, and on 100 columns and more adds `, waits for an agent`. A waiting reason wins.

Waiting reasons (codes of `queue.py`). A ticket id replaces the word when one ticket is the cause.

| code | word | code | word |
|---|---|---|---|
| `paused` | paused | `image_rebuild` | image build |
| `docker_gate` | no docker | `ticket_budget` | budget |
| `usage_gate` | usage | `ai_outage` | AI service |
| `tool_gate` | tool budget | `no_role` | no agent |
| `agents_total` | agents busy | `merge_lane` | merge queue |
| `no_slot` | agents busy | `merge_check` | verifying |
| `usage_slow` | usage | `parked_resolver` | resolver |
| `mcp_wait` | MCP | `ships_with` | `T-461` |
| `start_retry` | retry | `approval` | you: OK |
| `resolver_reserved` | resolver | `auto_merge_off` | you: merge |
| `wip_full` | merge queue | `merge_retry` | merge retry |
| `depends_on` | `T-461` | `no_branch` | no branch |
| `same_files` | same files | `release_wait` | release |
| `pingpong` | same files | `release_failed` | release failed |
| `yours_first` | after yours | `release_merge_in_flight` | merging |
| `status:<status>` | you |  |  |

Two merge queue stages have no queue code and have their own word:

| merge queue stage | word |
|---|---|
| landing | landing |
| merging | merging |

Work without AI says what it is, `no AI` and how long it takes (T-272): `▸ merge tests · no AI · 4 min`, under 100 columns
`▸ merge tests`. The words are in [queue.md](queue.md#what-runs-now-t-441).

Tags of the board cards (T-272) put `waiting` before the word: `waiting · T-461`, `waiting for you: merge`. Three differ:
`no_slot` and `agents_total` say `waiting for a free slot`, `usage_slow` says `waiting · paced`, and a merge that waits
for a free worker (`merge_check`) says `waiting · merge queue`.

Speed causes (`speed.py`); a held limit uses its code's word above.

| cause | word | cause | word |
|---|---|---|---|
| `week_pace` | week pace | `same_file_cap` | same files |
| `session_pace` | session pace | `no_work` | no work |
| `usage_line` | usage line | `full` | full speed |
| `unknown_usage` | usage unknown | `held` | waiting |
| `api_cap` | spend cap | `usage_pause` | usage |
| `paused` | paused | | |

The table beside them: [when koi starts again](glance-more.md#the-usage-table).

## Terminal

Under 100 columns a screen uses its narrow layout with fewer columns; a title that does not fit is cut with `...`.
Widths are terminal columns: a wide character (CJK, most emoji) counts as two.

### koi status

```text w80
koi shop  ● 1 of 2 agents · session pace   needs you 4

✗ Deploy to production failed: health check returned 502
  fix: koi run job deploy
! disk: 91% full   fix: koi doctor

session  ███|████░░░░░░░░░░░░░  36%  +23  slow  resets 04:09
week     █░░|░░░░░░░░░░░░░░░░░   3%  -11  ok    resets Thu

NOW   T-048  Retry a full check once when the m...  merge          ▸ verifying
      T-034  Knowledge sources: agents read an ...  review         ▸ running
YOU   T-054  Weekly job that updates the agent ...  blocks itself  ! answer
      T-055  Count MCP server usage per role an...  blocks itself  ! answer
      T-056  Explain why koi runs fewer agents ...  blocks itself  ! answer
             +1 more: koi get todo
NEXT  T-035  Keep the dashboard usable on a pho...  review         · usage
      T-036  Retry a full check once when the m...  review         · usage
      T-049  Run deploys and health checks on t...  merge          · merge queue
      T-043  Count MCP server usage per role an...  testing        · tool budget
      T-025  Run deploys and health checks on t...  planned        · same files
      T-023  Keep the dashboard usable on a pho...  planned        · T-034
             +31 more: koi get tickets

open 60: backlog 14 · planned 16 · building 3 · review 9 · testing 5 · merging 6
         you 3 · paused 4

RECENT  2026-12-24 23:48  T-063  done x2
        2026-12-24 23:48  T-067  started x2
```

```text w120
koi shop  ● 1 of 2 agents · session pace   needs you 4

✗ Deploy to production failed: health check returned 502   fix: koi run job deploy
! disk: 91% full   fix: koi doctor

session  ███|████░░░░░░░░░░░░░  36%  +23  slow  resets 04:09
week     █░░|░░░░░░░░░░░░░░░░░   3%  -11  ok    resets Thu

      ID     TITLE                                                          STAGE          NOW
NOW   T-048  Retry a full check once when the machine was busy              merge          ▸ verifying
      T-034  Knowledge sources: agents read an Obsidian vault first         review         ▸ running reviewer
YOU   T-054  Weekly job that updates the agent CLIs in the image            blocks itself  ! answer
      T-055  Count MCP server usage per role and show it in the dashboard   blocks itself  ! answer
      T-056  Explain why koi runs fewer agents than it may                  blocks itself  ! answer
             +1 more: koi get todo
NEXT  T-035  Keep the dashboard usable on a phone screen at 390 pixels      review         · usage
      T-036  Retry a full check once when the machine was busy              review         · usage
      T-049  Run deploys and health checks on the host after every release  merge          · merge queue
      T-043  Count MCP server usage per role and show it in the dashboard   testing        · tool budget
      T-025  Run deploys and health checks on the host after every release  planned        · same files
      T-023  Keep the dashboard usable on a phone screen at 390 pixels      planned        · T-034
             +31 more: koi get tickets

open 60: backlog 14 · planned 16 · building 3 · review 9 · testing 5 · merging 6 · you 3 · paused 4

RECENT  2026-12-24 23:48  T-063  done x2
        2026-12-24 23:48  T-067  started x2
```

With split ideas, `SPLIT` rows follow `NEXT`, one per idea with work left, closest to finished first (T-198). In place of a
stage they say how many parts are done, then which part waits for a person:

```text
SPLIT  T-077  Knowledge sources for every agent          2 of 3 done  -
       T-073  Dashboard redesign for phones and tablets  1 of 3 done  ! you: T-075
```

`YOU` shows at most 3 rows, then `+N more: koi get todo`. What blocks most comes first; in place of a stage each row says
what it blocks: `blocks T-023 +2` (other tickets or split parents), `blocks release +1` (the next release and one
more), `blocks itself` or `blocks nothing` (T-188). A line without items is left out.

### koi get tickets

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
T-043  1  testing   · tool budget Count MCP server usage per role and show it...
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
T-043  1  feature  testing   · tool budget     -  Count MCP server usage per role and show it in the dashboard
```

### koi get tickets --queue

```text w80
1 of 2 agents  slow: session pace

RUNNING   T-034  reviewer  opus   4m
MERGING   T-049 ▸ verifying, then T-050 T-051 T-052 T-053 T-048
NEXT      1 T-035   2 T-036   3 T-037   4 T-038   5 T-039

WAITS FOR      N  TICKETS
usage          8  T-015 T-016 T-017 T-018 T-019 T-020 T-021 T-022
tool budget    3  T-043 T-044 T-045
you            3  T-054 T-055 T-056
T-034          2  T-023 T-024
same files     2  T-025 T-026
```

```text w120
1 of 2 agents  slow: session pace

        ID     ROLE      MODEL  FOR  TITLE
RUNNING T-034  reviewer  opus    4m  Knowledge sources: agents read an Obsidian vault first
MERGING  T-049 ▸ verifying, then T-050 T-051 T-052 T-053 T-048
NEXT    1 T-035   2 T-036   3 T-037   4 T-038   5 T-039

WAITS FOR      N  TICKETS                                             STARTS WHEN
usage          8  T-015 T-016 T-017 T-018 T-019 T-020 T-021 T-022     session catches up
tool budget    3  T-043 T-044 T-045                                   the budget resets
you            3  T-054 T-055 T-056                                   you answer
T-034          2  T-023 T-024                                         T-034 is done
same files     2  T-025 T-026                                         those tickets merge
```

The global reason stands once, in the first line (`slow: session pace`, `paused: by you`, `paused: week pace, until
19:00`); the tickets it holds are then the row `held`. Sections without rows are left out. Every ticket id is shown:
long lists wrap inside their column. `STARTS WHEN` is only in the wide layout.

### koi get T-3

A card only: title, stage line (`✓` passed, `▸` now, plain = still ahead), why it waits, cost, next step, and where
the rest is. The goal, runs and handoff are in `koi describe T-023`. Stage words: plan, build, review, test, your OK, merge; a
custom stage uses its own title. Stages where nothing happens (`planned`) count as the one they lead to.

```text w80
T-023  Keep the dashboard usable on a phone screen at 390 pixels

✓ plan   ▸ build   review   merge
waits    T-034 (review ▸ running)
cost     $0.00   0 runs
next     starts by itself when T-034 is done

all of it: koi describe T-023
```

```text w120
T-023  Keep the dashboard usable on a phone screen at 390 pixels                                 P2 feature, normal risk

✓ plan   ▸ build   review   merge
waits    T-034  Knowledge sources: agents read an Obsidian vault first (review ▸ running)
cost     $0.00   0 runs
next     starts by itself when T-034 is done

all of it: koi describe T-023
```

### koi describe T-3

The one place for the sentence, the numbers and the setting, which stand first. The whole ticket follows.

```text w80
T-016  · usage

         USED                        PACE  NOW   RESETS
session  ███|████░░░░░░░░░░░░░  36%   +23  slow  2026-12-25 04:09
week     █░░|░░░░░░░░░░░░░░░░░   3%   -11  ok    2026-12-31 00:17
| = even pace, ends at your stop line

Session pacing: 1 of 2 agents.
Ends when session catches up.

setting  billing.pace (even)
change   koi set config billing.pace VALUE
```

```text w120
T-016  · usage

         USED                        PACE  NOW   RESETS
session  ███|████░░░░░░░░░░░░░  36%   +23  slow  2026-12-25 04:09
week     █░░|░░░░░░░░░░░░░░░░░   3%   -11  ok    2026-12-31 00:17
| = even pace, ends at your stop line

Session pacing: 1 of 2 agents.
Ends when session catches up.

setting  billing.pace (even)
change   koi set config billing.pace VALUE
```

### koi get usage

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
`1 of 2 agents · session pace`). While a window holds koi, the table also says when [koi starts again](glance-more.md#the-usage-table):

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

### koi get config

Changed settings first; defaults are counted, `-a` lists them.

```text w80
How koi runs: billing, limits, models, runner, git branches, notifications
SETTING                 VALUE      DEFAULT
project.repo            /srv/shop  (required)
limits.run_timeout_min  60         45
limits.max_same_file    1          3
git.work_branch         koi/dev    null
git.release_branch      main       null

216 more at default: koi -p shop get config -a
```

```text w120
How koi runs: billing, limits, models, runner, git branches, notifications
SETTING                 VALUE      DEFAULT     WHERE    WHAT
project.repo            /srv/shop  (required)  project  the project's git repository (required)
limits.run_timeout_min  60         45          project  minutes before a run is stopped
limits.max_same_file    1          3           project  most in-flight tickets that may touch the same...
git.work_branch         koi/dev    null        project  agents branch from here and auto-merge lands here...
git.release_branch      main       null        project  where releases live (null: main)

216 more at default: koi -p shop get config -a
```

### koi get models

```text w80
PICKS NOW
ROLE      SIZE    PICKS   EFFORT   WHY           OK    RUNS
builder   medium  sonnet  default  too few runs  100%     3
reviewer  medium  sonnet  default  too few runs  100%     3
uiux      small   haiku   low      too few runs  50%      2

Scores, effort, damage and reasons: koi -p shop get models -a
```

```text w120
PICKS NOW
ROLE      SIZE    PICKS   EFFORT   WHY           OK                         RUNS  AVG COST
builder   medium  sonnet  default  too few runs  ████████████████████ 100%     3     $0.36
reviewer  medium  sonnet  default  too few runs  ████████████████████ 100%     3     $0.43
uiux      small   haiku   low      too few runs  ██████████░░░░░░░░░░  50%     2     $0.40

Scores, effort, damage and reasons: koi -p shop get models -a
```

One row per model koi picks now. `OK` has a bar from 100 columns on; a score bar has no mark. `koi get models -a` has the
scores, effort, damage and reasons. Once enough medium builds started on the medium and on the strongest tier, one
sentence under the table says which tickets cost less, with the command when that is the medium tier.

## For contributors

`tests/test_glance_output.py` guards these rules for `status`, `get tickets` (also `--queue`), `get T-3`, `describe T-3`, `get usage`,
`get config`, `get models`, `doctor` and `get jobs`, at 80 and 120 columns and as a pipe: no line wider than the terminal
(in columns), no reason or line of 4 or more words twice (table headings may), no setting name in `status` and
`get` (except under the table of `get usage`), every bar with its percentage, and ASCII in a pipe apart from ticket titles. `--full` and `--all` output holds
agent text and is not checked. A command that fails it gets shorter words; the checks do not get weaker. A new status
command goes into the test's `COMMANDS`. Cut and pad text with `textfmt.clip`, `pad` and `table`, not with `len`.
