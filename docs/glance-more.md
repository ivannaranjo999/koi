# At a glance: doctor, jobs and dashboard

The rules, symbols, bar and words are in [glance.md](glance.md).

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

