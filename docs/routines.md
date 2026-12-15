# Routines registry

`src/koi/routines.py` lists everything koi does without an AI, read-only: the idle jobs (`selfcheck`, `image_rebuild`, see `koi.jobs`) and the engine routines `brain_upkeep`, `daily_digest`, `weekly_overhead`, `auto_release`, `branch_refresh`, `test_sweep`, `fallback_tool`, `issue_mirror` (not available yet) and `image_rebuild_after_release`.

- `overview(engine, now=None)`: one dict per routine: `name`, `title`, `kind` (`job`|`routine`), `schedule`, `enabled`, `reason` (for example "off: sweep.enabled is false"), `setting` (the config key that toggles it), `running`, `last_run`, `next_run`, `last_result`, `last_ok`, `last_error`, `duration_s`, `runnable`, `chip`.
- `chip`: `off`, `failing` (last run failed), `never ran` (on, koi has watched longer than the interval, no run), `overdue` (next run passed by more than half the interval plus 1 h), else `ok`. Event-driven or conditional routines (no fixed interval, e.g. `daily_digest`, which skips quiet days) are never overdue.
- `test_sweep`: `next_run` is last run + `sweep.interval_h` (the earliest next sweep), but its chip is only `ok`/`off`/`failing`, never `overdue` or `never ran`, because it runs only while koi is paused with no agent running.
- `setting` for jobs (and `image_rebuild_after_release`): `jobs.enabled` when `jobs.enabled` is false ("off: jobs.enabled is false"), else `jobs.disabled` (off: "off: <name> is in jobs.disabled"; on: the list that would turn it off).
- State: the engine calls `routines.report(engine, name, ok, result)` where a routine acts; it is stored under the state key `routine:<name>` (jobs keep `job:<name>`). `routines_since` marks when koi started watching. No config or schema change; missing keys read as "never ran".
- `history(engine, name, limit=20)`: recent store events of the routine. `run(engine, name)`: only jobs and `brain_upkeep`; anything else raises "not safe to run by hand".
