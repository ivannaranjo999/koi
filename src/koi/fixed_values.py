"""Values koi decides itself: they were settings once, and nobody had a reason to change them.

Read them as `fixed_values.NAME` when they are used, never copy them at import: a test can patch one, and turning one
back into a setting stays a small change. The key each one replaced is in `removed_settings.py`."""

from __future__ import annotations

# ---- the loop of `koi up`
TICK_SECONDS = 5  # between two rounds: quick enough for a person who waits, and a round without news costs almost nothing
REMOTE_SYNC_MINUTES = 5  # between fetches of the remote, and before a release step that failed is tried again

# ---- work at once
MAX_BACKGROUND = 2  # long commands without AI (tests, git refresh) beside the agents: more would slow the agents down
MAX_MERGING = 2  # more tickets than this waiting in Merging hold new builds: finish before starting

# ---- signs that a running agent hangs (`run_warnings.py`); koi only warns
WARN_QUIET_MIN = 10  # it wrote nothing for this long; most test runs are shorter
WARN_NO_CHANGE_MIN = 20  # it writes code but changed no file for this long; reading a large area takes less
