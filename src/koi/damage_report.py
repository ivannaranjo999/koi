"""Damage per ticket and per model (no AI): the measured diffs of `damage.py` plus what showed up after the merge,
reverts on the work or release branch and bug tickets that point to a merged ticket. `harm` feeds the model choice."""
from __future__ import annotations

import datetime as dt
import re
from functools import lru_cache

from koi import gitcore, gitops
from koi.engine_parts.common import BUILD_ROLES
from koi.pipeline_compare import _REVERT

_ID = re.compile(r"\bT-\d+\b")


@lru_cache(maxsize=16)
def _revert_log(repo: str, *tips: str) -> tuple[tuple[str, str], ...]:
    log = gitops.git("log", "--format=%cI %s", '--grep=^Revert "T-', *tips, "--", cwd=repo)
    found = []
    for line in log.splitlines():
        when, _, subject = line.partition(" ")
        if m := _REVERT.match(subject):
            found.append((m.group(1), when))
    return tuple(found)


def reverts(cfg) -> list[tuple[str, str]] | None:
    """(ticket id, time) per revert commit on the work or release branch; None when git cannot tell. Cached per tips."""
    g = cfg.git
    try:
        refs = [gitcore.base_ref(cfg.repo, g.remote, b) for b in dict.fromkeys((g.work_branch, g.release_branch)) if b]
        tips = [gitops.git("rev-parse", "--verify", "-q", r, cwd=cfg.repo) for r in refs if gitops.ref_exists(cfg.repo, r)]
        return list(_revert_log(str(cfg.repo), *tips)) if tips else None
    except (gitcore.GitError, OSError, TypeError):
        return None


def was_merged(t, merged_at: dict[str, str]) -> bool:
    """The ticket has the commit of its merge, or koi decided one (`merged_at`, `_merge_times`)."""
    return bool(t.meta.get("merged") or t.id in merged_at)


def merged_ids(store, tickets) -> set[str]:
    at = _merge_times(store)
    return {t.id for t in tickets if was_merged(t, at)}


def bugs(tickets, merged_at: dict[str, str]) -> list[tuple[str, str, str]]:
    """(ticket, bug, day the bug was filed) for each bug that points to a merged ticket. `caused_by` decides;
    without it the bug's title and text must name exactly one ticket merged before it (several are a guess)."""
    by_id = {t.id: t for t in tickets}
    out = []
    for b in tickets:
        if b.kind != "bug" or b.meta.get("resolution") == "not_a_bug":
            continue
        day = str(b.meta.get("created") or "")[:10]

        def merged(tid: str) -> bool:
            t = by_id.get(tid)
            return t is not None and tid != b.id and was_merged(t, merged_at)

        cause = str(b.meta.get("caused_by") or "")
        if cause:
            hits = [cause] if merged(cause) else []
        else:
            text = f"{b.title}\n{b.body.split(chr(10) + '## Log', 1)[0]}"
            hits = [i for i in dict.fromkeys(_ID.findall(text))
                    if merged(i) and i != b.meta.get("parent") and by_id[i].number < b.number
                    and merged_at.get(i, "")[:10] <= day]
            hits = hits if len(hits) == 1 else []
        out += [(i, b.id, day) for i in hits]
    return out


def _merge_times(store) -> dict[str, str]:
    return {r["ticket_id"]: r["ts"] for r in store.db.execute(
        "SELECT ticket_id, MIN(ts) AS ts FROM decisions WHERE kind = 'merge' AND choice = 'merged' GROUP BY ticket_id")}


def _build_runs(store) -> dict[str, list]:
    roles = (*BUILD_ROLES, "programmer")  # old runs: a role koi had until T-556
    marks = ",".join("?" * len(roles))
    out: dict[str, list] = {}
    for r in store.db.execute(f"SELECT id, ticket_id, role, model, quality, started_at FROM runs WHERE role IN ({marks})"
                              " AND status = 'finished' AND model IS NOT NULL ORDER BY id", roles):
        out.setdefault(r["ticket_id"], []).append(r)
    return out


def _utc(ts: str) -> str:
    d = dt.datetime.fromisoformat(ts)
    return (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc).isoformat()


def _author(runs: list, when: str):
    """The coding run that made the merged code: the last good one started before `when` (a time, or a whole day)."""
    end = _utc(when) if "T" in when else f"{when}T99"
    before = [r for r in runs if _utc(r["started_at"]) <= end]
    return next((r for r in reversed(before) if r["quality"] == 1), before[-1] if before else None)


def late(cfg, store, tickets) -> tuple[list[tuple[str, str, str, str]], bool]:
    """What showed up after the merge: ((ticket, "revert" | "bug", bug id, when), ...) and whether git could tell the
    reverts. The one rule for `koi get cost`, the model choice and `build_compare`."""
    back = reverts(cfg)
    found = [(tid, "revert", "", ts) for tid, ts in back or []]
    return found + [(tid, "bug", bug, day) for tid, bug, day in bugs(tickets, _merge_times(store))], back is not None


def _late(cfg, store, tickets, runs) -> tuple[list[tuple], bool]:
    """`late` with the coding run to blame (or None) in place of the time."""
    found, known = late(cfg, store, tickets)
    return [(tid, kind, bug, _author(runs.get(tid, []), when)) for tid, kind, bug, when in found], known


def _own(rows) -> list[tuple]:
    """(row, outside lines, deleted tests, unrelated) this run added over the ticket's previous measured run."""
    out, prev = [], None
    for r in rows:
        p = prev if prev is not None and prev["ticket_id"] == r["ticket_id"] else None
        out.append((r, max(0, r["outside_lines"] - (p["outside_lines"] if p else 0)),
                    max(0, r["deleted_tests"] - (p["deleted_tests"] if p else 0)),
                    bool(r["unrelated"] and not (p and p["unrelated"]))))
        prev = r
    return out


def harm(cfg, store, tickets) -> dict[int, float]:
    """run id -> 0..1 for the model choice: 1 when its ticket was reverted or got a bug after the merge; 0.5 for
    deleting tests and 0.5 for deleting unrelated code, both only without a reason."""
    out: dict[int, float] = {}
    for r, _, tests, unrelated in _own(store.damage_rows()):
        h = 0.0 if r["reason"] else 0.5 * bool(tests) + 0.5 * unrelated
        if h:
            out[r["run_id"]] = h
    for _, _, _, run in _late(cfg, store, tickets, _build_runs(store))[0]:
        if run is not None:
            out[run["id"]] = 1.0
    return out


def report(cfg, store, tickets, only: set[str] | None = None) -> dict:
    """`tickets`: those with any damage, worst first. `models`: every model with measured or blamed coding runs.
    `only`: ticket ids to look at (None: all). A ticket's numbers are those of its last measured run."""
    runs = _build_runs(store)
    after, known = _late(cfg, store, tickets, runs)
    per_t: dict[str, dict] = {}
    per_m: dict[str, dict] = {}

    def ticket(tid: str) -> dict:
        return per_t.setdefault(tid, {"ticket": tid, "model": None, "reverts": 0 if known else None, "bugs": [],
                                      "outside_lines": None, "deleted_tests": 0, "sent_back": 0})

    def model(name: str) -> dict:
        return per_m.setdefault(name, {"_tickets": set(), "reverts": 0 if known else None, "bugs": 0,
                                       "outside_lines": 0, "deleted_tests": 0, "sent_back": 0})

    for r, lines, tests, _ in _own(store.damage_rows()):
        if only is not None and r["ticket_id"] not in only:
            continue
        t, m = ticket(r["ticket_id"]), model(r["model"] or "?")
        t.update(model=r["model"], outside_lines=r["outside_lines"] if r["planned"] else None,
                 deleted_tests=r["deleted_tests"], sent_back=t["sent_back"] + r["sent_back"])
        m["_tickets"].add(r["ticket_id"])
        m["outside_lines"] += lines
        m["deleted_tests"] += tests
        m["sent_back"] += r["sent_back"]
    for tid, kind, bug, run in after:
        if only is not None and tid not in only:
            continue
        t = ticket(tid)
        if run is not None:
            t["model"] = run["model"]
            model(run["model"])["_tickets"].add(tid)
        if kind == "revert":
            t["reverts"] += 1
        else:
            t["bugs"].append(bug)
        if run is not None:
            model(run["model"])["reverts" if kind == "revert" else "bugs"] += 1

    def weight(t: dict) -> tuple:
        return ((t["reverts"] or 0) + len(t["bugs"]), t["sent_back"], t["deleted_tests"], t["outside_lines"] or 0)

    bad = sorted((t for t in per_t.values() if any(weight(t))), key=lambda t: (*(-x for x in weight(t)), t["ticket"]))
    return {"tickets": bad, "models": {k: {"tickets": len(m.pop("_tickets")), **m} for k, m in sorted(per_m.items())}}
