"""The Pond page (`GET /api/pond`): one row per running agent and per piece of work without AI, across all projects (they share the machine and the usage
limit). What runs comes only from the saved queue snapshot of each project (the one source, as in the Queue tab); the
run's stream only adds facts about a row. Read-only; every sentence the page shows is built here or in the modules used.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from koi import activities, config as config_mod, feed, glance, queue, run_load, run_signals, run_warnings, streamfile
from koi.store import Store
from koi.web import common
from koi.web.api_activity import _run_stream
from koi.web.common import ApiError

QUIET = "The pond is quiet: no agent is running."
# Work without AI gets its young fish only once it has run this long (seconds), so nothing darts in and out: a branch
# refresh or a resolve by rules ends within seconds, merge tests, sweeps and release tests take minutes.
FISH_AFTER = 10

# (project, run id) -> (stamp of the stream, phase and tokens, signals). A stream grows to megabytes and the page asks
# every few seconds, so it is parsed again only when its size or time changed. Runs that left the pond are dropped.
_parsed: dict[tuple[str, int], tuple[tuple, feed.Feed, dict]] = {}


def pond_view() -> dict:
    """`agents`: those with a warning first, then the longest running. `empty`: the sentence when there is none.
    `notes`: the projects that could not be read."""
    state = common.read_state()
    running = (state.get("supervisor") or {}).get("running")
    agents: list[dict] = []
    work: list[dict] = []
    notes: list[str] = []
    seen: set[tuple[str, int]] = set()
    for name in config_mod.projects():
        try:
            store = Store(common.load_project(name).db_path)
            rows = (queue.load(store) or {}).get("running") or []
            agents += _project_agents(name, store, rows, state, seen)
            if running:  # a stopped koi does none of it; its last snapshot may still list some
                work += _project_work(name, rows)
        except Exception:  # one broken project must not hide the others
            notes.append(f"koi cannot read the project {name}.")
    for key in list(_parsed):
        if key not in seen:
            _parsed.pop(key, None)
    agents.sort(key=lambda a: (not a["warnings"], a["started_at"] or "9"))
    work.sort(key=lambda w: w["since"] or "")
    return {"agents": agents, "work": work, "notes": notes, "empty": QUIET if running else glance.START}


def _project_work(name: str, rows: list[dict]) -> list[dict]:
    """One entry per piece of work without AI: the rows of one `activity` (tickets that merge together) are one."""
    pieces: dict[str, list[dict]] = {}
    for row in rows:
        if not activities.is_ai(row):
            pieces.setdefault(str(row.get("activity") or row.get("id")), []).append(row)
    out = []
    for key, same in pieces.items():
        first, tickets = same[0], [r["ticket"] for r in same if r.get("ticket")]
        title = first.get("title") or str(first.get("id") or key)
        since = first.get("since")
        out.append({"project": name, "key": key, "tickets": tickets, "since": since,
                    "title": f"{title} and {len(tickets) - 1} more" if len(tickets) > 1 else title,
                    "label": activities.label(first, unicode=False), "verb": activities.verb(first),
                    "fish": _long_enough(since)})
    return out


def _long_enough(since: str | None) -> bool:
    """Also when koi does not know since when: hiding the work for ever would be worse."""
    try:
        then = dt.datetime.fromisoformat(str(since).replace("Z", "+00:00"))
        return (dt.datetime.now(dt.timezone.utc) - then).total_seconds() >= FISH_AFTER
    except (ValueError, TypeError):
        return True


def _project_agents(name: str, store: Store, rows: list[dict], state: dict, seen: set) -> list[dict]:
    warned = run_warnings.saved(store)
    return [_agent(name, row, store, state, warned, seen) for row in rows if activities.is_ai(row)]


def _run_id(row: dict) -> int | None:
    kind, _, number = str(row.get("activity") or "").partition(":")
    return int(number) if kind == "run" and number.isdecimal() else None


def _agent(name: str, row: dict, store: Store, state: dict, warned: dict, seen: set) -> dict[str, Any]:
    """What the queue says about the agent, plus what its run tells; a value nobody reported is empty."""
    run_id = _run_id(row)
    run = store.run(run_id) if run_id is not None else None
    ticket = row.get("ticket")
    out: dict[str, Any] = {
        "project": name, "run": run_id if run else None, "ticket": ticket, "title": row.get("title") or "",
        "role": row.get("role") or "", "role_name": str(row.get("doing") or row.get("role") or "agent").replace("_", " "),
        "model": "" if row.get("model") in (None, "?") else row["model"],  # "?": the tool named none
        "started_at": (run["started_at"] if run else None) or row.get("since"),
        "ended_at": run["ended_at"] if run else None,
        "running": bool(run) and run["status"] == "running", "phase": "", "cost": "", "load": "",
        "signals": {"files": "", "tests": "", "turns": ""}, "warnings": [], "warning_word": "",
    }
    if not run:
        return out
    facts, signals = _facts(name, run, seen)
    if facts:
        summary = feed.summary(run, facts)
        out["phase"] = summary["phase"]
        out["cost"] = dict(summary["facts"]).get("Cost", "")
        out["signals"] = {k: signals["texts"][k] for k in out["signals"]}
    if out["running"]:
        out["load"] = run_load.text(state, name, run_id)
        out["warnings"] = [w["text"] for w in run_warnings.of_run(warned, run_id)]
        if out["warnings"]:
            out["warning_word"] = glance.warning_word(run_warnings.of_run(warned, run_id))
    return out


def _facts(name: str, run, seen: set) -> tuple[feed.Feed | None, dict]:
    """(phase and tokens, signals) of the run's stream; (None, {}) when the stream may not be read."""
    try:
        _, path = _run_stream(name, run["id"])
    except (ApiError, OSError):
        return None, {}
    running = run["status"] == "running"
    key = (name, run["id"])
    seen.add(key)
    stamp = (running, run["max_turns"], _stamp(path), _stamp(streamfile.packed(path)))
    kept = _parsed.get(key)
    if kept and kept[0] == stamp:
        return kept[1], kept[2]
    shown = feed.read(path, running)
    facts = feed.Feed(phase=shown.phase, tokens=shown.tokens)  # not the lines: they would stay in memory
    signals = run_signals.signals(shown, run["max_turns"])
    _parsed[key] = (stamp, facts, signals)
    return facts, signals


def _stamp(path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns
