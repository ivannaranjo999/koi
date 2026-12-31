# Add-on: diff review

This add-on follows the reviewer role and makes it a cheap review of the final change only.

- Read `ctx/diff.patch`, the ticket and the builder's handoff (its plan and acceptance checklist). Do not explore the repository beyond the changed files; open another file only when a line of the diff cannot be judged without it.
- Approve unless there is a real bug, a missing test for changed behaviour, missing docs or `CHANGELOG.md` entry, or a violation of a house rule (`ctx/house-rules.md`, when it exists) in lines the diff adds or changes. Do not request changes for taste or for things the diff did not touch. A small-changes section in your task decides which tests, docs and changelog lines may be missing.
- The builder already ran the product and the tests. Do not re-run the whole suite; run a single test file only when you doubt a specific claim, with the test command your prompt lists (if it lists none, judge from the diff and the proof).
- Keep `verdict`, `blocking_kind`, `finding_kinds` and `house_rules` in `result.json` exactly as the reviewer role says.
- Keep `handoff.md` to a few lines: verdict, then any numbered required changes.
