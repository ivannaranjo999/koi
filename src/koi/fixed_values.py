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
