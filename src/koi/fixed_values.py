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
MAX_RESOLVERS = 1  # conflict resolvers at once: each merges onto the newest target branch, a second would work on an old one

# ---- signs that a running agent hangs (`run_warnings.py`); koi only warns
WARN_QUIET_MIN = 10  # it wrote nothing for this long; most test runs are shorter
WARN_NO_CHANGE_MIN = 20  # it writes code but changed no file for this long; reading a large area takes less

# ---- how often koi tries again before the next step; a limit that ends in a person's decision must stay small
MAX_ATTEMPTS = 2  # failed runs per stage: one retry rides out a bad run, a second failure needs a new plan
MAX_BOUNCES = 3  # rejections by a review or another step before the builder re-plans
MAX_CONFLICT_RETRIES = 3  # merge conflicts in a row sent back for a rebase (not bounces) before a person is asked
MAX_REPLANS = 1  # times the builder re-plans a stuck ticket before a person is asked: a second plan rarely helps
MAX_RESOLVER_RUNS = 3  # conflict resolver runs per ticket, never reset: a ticket that needs more conflicts again and again

# ---- when `git.release: auto` releases (`release_decide.py`, `engine_parts/release_auto.py`)
RELEASE_EVERY = 5  # merged tickets that are enough on their own: a release stays small enough to look through
RELEASE_IDLE_BLOCKED_HOURS = 24  # only tickets that wait for a person are left, untouched for this long: they may take days
RELEASE_MAX_WAIT_DAYS = 3  # finished work without a clear signal (only docs, or unsure) is released after this long
RELEASE_DEBOUNCE_MINUTES = 10  # quiet time after the last merge, so a burst of merges ships as one release

# ---- turn cap of a run, learned from past runs (`modelstats.turn_cap`)
# built-in turns per role, the floor of the learned cap: building takes the most, a review or one conflict much less
ROLE_TURNS = {"builder": 60, "uiux": 30, "reviewer": 25, "resolver": 30, "architect": 60}
OWN_ROLE_TURNS = 60  # a role of the project's own: koi cannot know its work, so it gets as much room as the builder
TURN_CAP_FACTOR = 3  # highest learned cap, as a multiple of the role's turns: room to grow, no runaway run

# ---- model routing: `models.quality_bias` is the one knob on top. The two built-in tables are
# `role_defaults._default_routing` (tier per role and ticket size) and `effort.default_table` (thinking effort)
DEFAULT_COMPLEXITY = "medium"  # of a ticket no agent has rated: the middle guess
ESCALATE_AFTER = 2  # failures of a stage per tier step: one failure is often bad luck, two point at the model

# ---- learning which model is good enough (`modelstats.py`)
LEARN_MAX_WORSE = 0.10  # a cheaper model may score this far below the best one: within the noise of a few runs
LEARN_MIN_SAMPLES = 5  # judged runs a model needs before it counts: fewer is chance
LEARN_EXPLORE_RATE = 0.1  # chance to try one tier below the default: enough to learn, little to lose
LEARN_HALF_LIFE_DAYS = 30  # older runs weigh less: models and the project change
LEARN_DAMAGE_WEIGHT = 1.0  # how much damage (reverts, later bugs, deleted tests) lowers a good run: in full

# ---- pacing of the Claude usage windows (`pacing.py`, `budget.py`): `billing.pace` and `billing.reserve_for_me` are the
# knobs; these shape the way to the stop line
PACE_WEEK_FULL = 0.05  # full speed while the week is at most this far ahead of its even pace: one busy day fits in
PACE_WEEK_SLOW = 0.10  # 1 agent up to this far ahead, then koi waits; both shrink towards the reset
PACE_RESUME_MARGIN = 2  # points under the limit where a paused window goes on: with 0 koi would pause again in a minute
SLOW_BAND = 0.2  # 1 agent this far below the stop line, for a window that is not paced: running agents still use tokens
WARN_AT = 0.8  # api billing: warn at this share of a cap, while there is still time to raise it

# ---- the fallback tool (`fallback.py`)
FALLBACK_MAX_COMPLEXITY = "small"  # larger tickets wait for the main tool: the fallback is usually the weaker model

# ---- the project brain (`brain.py`, `brain_rules.py`): the notes every run reads first, so they stay cheap
BRAIN_MAX_NOTE_LINES = 60  # a longer note is split into an index and sub-notes
BRAIN_MAX_CONTEXT_BYTES = 24000  # area notes and outlines stop being added to a run's context past this size
BRAIN_APPEND_ONLY = ("Decisions.md", "Log.md")  # the project's history: agents only add lines, never replace it

# ---- code size (`codesize.py`, `engine_parts/damage_gate.py`): `code.max_file_lines` is the one knob
TEST_FILE_FACTOR = 2  # a test file may be this many times longer: cases stand side by side and read one at a time
MAX_UNRELATED_LINES = 40  # removed outside the plan's files: more than a tidy-up on the way


def test_file_lines(max_file_lines: int) -> int:
    """The line limit of a test file; 0 stays "no limit"."""
    return max_file_lines * TEST_FILE_FACTOR


# ---- health checks of MCP servers (`mcp_health.py`, `engine_parts/mcp_gate.py`)
MCP_HEALTH_INTERVAL_MIN = 30  # between background checks: a server that dies is noticed without asking it all the time
MCP_HEALTH_CACHE_S = 300  # a result this young lets a run start without another check
MCP_HEALTH_TIMEOUT_S = 30  # one check: a server started by npx or Docker can take this long the first time
MCP_HEALTH_SLOW_MS = 3000  # a slower answer is shown as slow; the server still counts as working

# ---- the local AI server (`local_ai.py`)
LOCAL_WIRE_API = "responses"  # the only API current Codex versions speak

# ---- the dashboard (`dashboard.py`, `devices.py`)
DASHBOARD_IMAGE = "koi-dash:latest"  # koi builds it itself and rebuilds it with every new version
DEVICE_DAYS = 30  # a paired device stays signed in: a phone used once a month pairs again, a lost one runs out

# ---- daily backups (`home_backup.py`)
BACKUP_KEEP = 7  # archives that stay: a week to notice a mistake, and they are small

# ---- test sweeps while paused (`sweep.py`, `engine_parts/idle.py`)
SWEEP_RERUNS = 3  # of failing tests: all fail = failing, any pass = flaky
SWEEP_INTERVAL_H = 12  # before the same commit is swept again; a new commit is swept right away

# ---- tickets koi files itself (`autoideas.py`)
IDEAS_MAX_OPEN = 10  # no new one while this many are open: they must not bury the person's own tickets
IDEAS_MAX_PER_DAY = 5  # filed per day, so one bad day does not fill the list
OUTCOME_STREAK = 3  # unverified, skipped or failed outcomes of one routine in a row that raise a health alert
