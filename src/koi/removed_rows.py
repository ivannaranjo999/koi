"""The table of settings koi no longer has: one row per key, with what koi does now. `removed_settings` applies it.

Temporary, like `removed_settings`."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from koi import fixed_values, removed_code, removed_models, role_defaults

UNUSED = object()  # nothing read the key, so no value takes its place


@dataclass(frozen=True)
class Removed:
    key: str  # dotted; `*` stands for any one name (a role, a size)
    fixed: Any = UNUSED  # what koi always uses now
    carry: Callable[[Any], tuple[str, Any] | None] | None = None  # old value -> (dotted key, value) that keeps it
    words: str = ""  # says what koi does now where `fixed` alone would not
    # for a `*` key whose old default depended on the name: (that name, old value) -> what koi does now, "" for no change
    told: Callable[[str, Any], str] | None = None
    # for a whole section: (its key, old value, `quality_bias` in force) -> what each lost cell was and is now
    cells: Callable[[str, Any, str], list[str]] | None = None
    # (old value, this file's settings, the `defaults:` of koi.yaml) -> what koi does now, "" for no change
    beside: Callable[[Any, Any, Any], str] | None = None


def _agents_of_a_role(role: str, value: Any) -> str:
    if value == {"builder": 2, "reviewer": 2}.get(role, 1):  # the old defaults
        return ""
    if role in ("resolver", "architect"):
        return "now always 1"
    return "now only billing.max_parallel limits it"


def _turns_of_a_role(role: str, value: Any) -> str:
    turns = role_defaults.turns(role)  # also the old defaults
    if value == turns:
        return ""
    if role == "resolver":  # its cap is not learned
        return f"now always {turns}"
    return f"now koi's own {turns} turns are the floor of the learned cap (a stage's max_turns still counts)"


# Keys of a project file, and of `defaults:` in koi.yaml.
PROJECT = (
    Removed("limits.tick_seconds"),
    Removed("limits.warn_quiet_min", fixed_values.WARN_QUIET_MIN),
    Removed("limits.warn_no_change_min", fixed_values.WARN_NO_CHANGE_MIN),
    Removed("limits.max_background", fixed_values.MAX_BACKGROUND),
    Removed("limits.max_merging", fixed_values.MAX_MERGING),
    Removed("limits.remote_sync_minutes", fixed_values.REMOTE_SYNC_MINUTES),
    Removed("limits.max_attempts", fixed_values.MAX_ATTEMPTS),
    Removed("limits.max_bounces", fixed_values.MAX_BOUNCES),
    Removed("limits.max_conflict_retries", fixed_values.MAX_CONFLICT_RETRIES),
    Removed("limits.max_replans", fixed_values.MAX_REPLANS),
    Removed("limits.max_resolver_runs", fixed_values.MAX_RESOLVER_RUNS),
    Removed("limits.conflict_resolver", True),
    Removed("limits.learn_turns", True),
    # 0 was the default and meant what koi does now
    Removed("limits.max_turns_cap", 0, words=f"{fixed_values.TURN_CAP_FACTOR}x the role's built-in turns"),
    Removed("git.release_every", fixed_values.RELEASE_EVERY),
    Removed("git.release_idle_blocked_hours", fixed_values.RELEASE_IDLE_BLOCKED_HOURS),
    Removed("git.release_max_wait_days", fixed_values.RELEASE_MAX_WAIT_DAYS),
    Removed("git.release_debounce_minutes", fixed_values.RELEASE_DEBOUNCE_MINUTES),
    Removed("git.release_ask_model", True),
    Removed("git.open_pr", True),
    Removed("git.verify_related_first", True),
    Removed("git.delete_merged_branch", True),
    Removed("git.integrate_early", True),
    Removed("git.commit_identity"),  # `_move_identity` takes it first: what it meant depends on both files
    Removed("roles.*.max_parallel", told=_agents_of_a_role),
    Removed("roles.*.max_turns", told=_turns_of_a_role),
    Removed("models.routing", cells=removed_models.routing),
    Removed("models.effort", cells=removed_models.efforts),
    Removed("models.learning", cells=removed_models.learning),
    Removed("models.default_complexity", fixed_values.DEFAULT_COMPLEXITY),
    Removed("models.escalate", True),
    Removed("models.escalate_after", fixed_values.ESCALATE_AFTER),
    Removed("billing.pace_week_full", fixed_values.PACE_WEEK_FULL),
    Removed("billing.pace_week_slow", fixed_values.PACE_WEEK_SLOW),
    Removed("billing.pace_resume_margin", fixed_values.PACE_RESUME_MARGIN),
    Removed("billing.slow_band", fixed_values.SLOW_BAND),
    Removed("billing.warn_at", fixed_values.WARN_AT),
    Removed("runner.tool_check_paid", False, words="off: koi never pays for a test prompt"),
    Removed("runner.mounts_rw"),  # in a project file `_move_mounts` takes it first; machine-wide it never counted
    Removed("fallback_stages"),  # `_move_fallback` takes it first: what changes depends on `fallback_tool`
    Removed("fallback_max_complexity", fixed_values.FALLBACK_MAX_COMPLEXITY),
    Removed("brain.max_note_lines", fixed_values.BRAIN_MAX_NOTE_LINES),
    Removed("brain.max_context_bytes", 24000, words="without a limit: every map note goes into a run"),
    Removed("brain.append_only", list(fixed_values.BRAIN_APPEND_ONLY)),
    Removed("brain.skeleton", True),
    Removed("code.max_test_file_lines", beside=removed_code.test_lines),
    Removed("code.max_unrelated_lines", fixed_values.MAX_UNRELATED_LINES),
    Removed("mcp.health_interval_min", fixed_values.MCP_HEALTH_INTERVAL_MIN),
    Removed("mcp.health_cache_s", fixed_values.MCP_HEALTH_CACHE_S),
    Removed("mcp.health_timeout_s", fixed_values.MCP_HEALTH_TIMEOUT_S),
    Removed("mcp.health_slow_ms", fixed_values.MCP_HEALTH_SLOW_MS),
    Removed("mcp.health_on_down", "wait"),
    Removed("skills.design_guide", True),
    Removed("local.wire_api", fixed_values.LOCAL_WIRE_API),
    Removed("sweep.reruns", fixed_values.SWEEP_RERUNS),
    Removed("sweep.interval_h", fixed_values.SWEEP_INTERVAL_H),
    Removed("auto_ideas.max_open", fixed_values.IDEAS_MAX_OPEN),
    Removed("auto_ideas.max_per_day", fixed_values.IDEAS_MAX_PER_DAY),
    Removed("auto_ideas.outcome_streak", fixed_values.OUTCOME_STREAK),
    Removed("jobs.enabled"),  # `_move_jobs` takes it first: what it meant depends on both files
)
# Keys at the top of koi.yaml.
MACHINE = (
    Removed("tick_seconds", fixed_values.TICK_SECONDS),
    Removed("dashboard_image", fixed_values.DASHBOARD_IMAGE),
    Removed("dashboard_device_days", fixed_values.DEVICE_DAYS),
    Removed("backup_keep", fixed_values.BACKUP_KEEP,
            words=f"{fixed_values.BACKUP_KEEP}: koi makes a backup every day and deletes older ones"),
    Removed("home_max_gb", 0, words="without a size limit: only runs.keep_days deletes old run folders"),
)
