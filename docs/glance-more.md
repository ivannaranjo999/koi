# At a glance: doctor, jobs, dashboard and Telegram

The rules, symbols, bar and words are in [glance.md](glance.md).

## koi doctor

Problems first (failures, then warnings), each with its fix on a line of its own, never wrapped or cut, so a command
can be copied. Passing checks collapse to one line; `koi doctor -a` (`--all`) lists them. A summary line follows, then finished tickets
whose commits were never merged, each with the command that shows them.

```text w80
✗ fail  docker    not reachable
        fix: install/start Docker and make sure your user can run `docker info`
! warn  telegram  half configured
        fix: set TELEGRAM_BOT_TOKEN
✓ ok    12 ok: repo, base branch ... (koi doctor -a lists them)
```

## koi job ls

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

Same words, symbols and bars. Scope: Summary, Speed panel, pause line, health alerts, Queue tab. A bar is a
graphic there (same rounding rules not needed: exact percent width), with the mark as a 2px line and the
number as text. Each bar has a text label for screen readers: `session: 36% used, even pace 13%, slow`.

| part | shows first | behind a closed "why" |
|---|---|---|
| Top-bar pill | `■□ 1/2 · session pace` | (opens the panel) |
| Speed panel | agents `1/2` + word; one row per window: name, bar, used, pace, word, reset | the sentence, time passed, even pace, bands as they are now, settings with their command |
| Pause line | `‖ paused · by you` or `‖ paused · usage · until 02:59` | what still runs, how to resume |
| Health alerts | one row each: symbol, name, fact (`✗ deploy production · 502`) | full text and the fix |
| Queue tab | counts, running, then `waits for` groups: word + count + ids | each ticket's sentence and setting |

A usage bar has a line where koi stops (your reserve) and a line for the even pace. The top bar,
Summary and the speed panel draw the same bar (`usageTrack` in `glance.js`) and take its words from one function,
`usageWords`; a line koi cannot know is left out. The states have no new words.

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
| agent may be stuck | `! T-052: No output for 10 min, still running: pytest -q`, then how to look and how to stop it |
| failed ticket | `✗ T-052 failed · 2 attempts · exit code 1`, then `→ /retry T-052` |
| release | `✓ release v0.10.52 · 6 tickets` |
| release failed | `✗ release failed · tests, exit 1` |
| deploy | `✓ deploy production · c14eff0` |
| deploy failed | `✗ deploy production failed · exit code 1`, then the command to try again |
| job failed | `✗ job tool_update failed · npm: no answer` |
| paused | `‖ paused · session 90% · until 02:59` (a day away or more: `until Tue 19:00`) |
| AI service down | `‖ Claude waits · AI service down · until 02:59` |
| resumed | `● running · session 3%, week 40%` |
| speed | `■□ 1/2 · session pace · 36%, +23` |
| health | `! disk 91% full` |

Digest (the only message with more lines; `koi digest` prints the same). Every fact has one short line, a section
without content is left out, `needs you` is always in the first line:

```text w80
koi shop  ● running 1/2   needs you 3
done 4 · failed 0 · $3.10
session 36% slow · week 3% ok · week ~21% by reset
! T-054 needs a decision
→ koi retry T-054 --note "your answer"
since 12-24 02:13, until 12-25 02:13
```

Then, when there is something to say: `koi resumes`, `merged:`, `unreleased`, `cost by role:`, `runs first:`, routines,
ideas filed and `35 ideas skipped: open cap reached`. `failed` counts tickets held because their runs failed. At most 3 needs and 8 rows per list, then `+N more`.

### /status and /usage

Answers to a command, so more than one line. Header, why fewer agents run (unless a usage line says it), problems,
usage, what runs, what waits (a count per short word), what needs you with its command. Five rows per list, then
`+N more`. No columns or bars: a phone uses a proportional font. The full text is in `/show` and `/why`.

```text w80
koi shop  ● running 1/2   needs you 1
session 36% · slow · resets 04:09
week 3% · ok · resets Thu
▸ T-034 reviewer · Knowledge sources: agents read an Obsi...
waiting:
· usage 8
· same files 2
! T-054 which server?
→ /retry T-054 your answer
open tickets 60
```
