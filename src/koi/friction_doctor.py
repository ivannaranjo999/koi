"""Doctor warning: a role whose recent runs keep running out of turns or keep getting commands refused (no AI)."""

from __future__ import annotations

import json
from pathlib import Path

RECENT = 10  # latest finished runs of each role
MIN_RUNS = 5  # fewer runs say nothing yet
MANY_REFUSED = 3  # refused commands in one run
TAIL_BYTES = 512 * 1024  # the result event is the last line of the transcript


def refused(workdir: str | None) -> int:
    """How many tool calls of a run were refused (Claude's result event); 0 when unknown."""
    path = Path(workdir or "") / "out" / "stream.jsonl"
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            lines = f.read().splitlines()
    except OSError:
        return 0
    for line in reversed(lines):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            denials = event.get("permission_denials")
            return len(denials) if isinstance(denials, list) else 0
    return 0


def current_roles(cfg) -> set[str]:
    """Roles this project can still start. Runs of other roles stop coming, so their warning could never clear."""
    from koi.board import Board
    from koi.engine_parts.common import startable_roles
    from koi.prompts import STANDALONE_ROLES
    from koi.arch_review import ROLE as ARCHITECT
    roles = startable_roles(cfg.workflow, {t.status for t in Board(cfg.board_dir).tickets()})
    roles |= {ARCHITECT} if cfg.architecture_review.enabled else set()
    return roles | set(STANDALONE_ROLES if cfg.limits.conflict_resolver else ())


def problems(store, roles: set[str]) -> list[tuple[str, str]]:
    """(role, what keeps happening) for each of `roles` where at least half of the recent runs had the problem."""
    out = []
    ran = [r[0] for r in store.db.execute("SELECT DISTINCT role FROM runs ORDER BY role")]
    for role in (r for r in ran if r in roles):
        rows = store.db.execute(
            "SELECT outcome, workdir FROM runs WHERE role = ? AND status != 'running' AND num_turns > 0"
            " ORDER BY id DESC LIMIT ?", (role, RECENT)).fetchall()
        n = len(rows)
        if n < MIN_RUNS:
            continue
        short = sum(1 for r in rows if str(r["outcome"] or "").startswith("max_turns"))
        blocked = sum(1 for r in rows if refused(r["workdir"]) >= MANY_REFUSED)
        said = [f"{short} of {n} ran out of turns"] if short * 2 >= n else []
        said += [f"{blocked} of {n} had {MANY_REFUSED}+ commands refused"] if blocked * 2 >= n else []
        if said:
            out.append((role, ", ".join(said)))
    return out


def check_friction(cfg) -> list:
    from koi.doctor import Check
    from koi.store import Store
    try:
        found = problems(Store(cfg.db_path), current_roles(cfg))
    except Exception:  # noqa: BLE001  never breaks doctor
        return []
    return [Check(f"runs {role}", False, f"last runs: {what}",
                  f"raise roles.{role}.max_turns (or the stage's max_turns), or allow the commands in "
                  f"roles.{role}.tools; `koi logs TICKET` shows them", required=False) for role, what in found]
