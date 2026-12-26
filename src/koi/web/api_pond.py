"""The Pond page (`GET /api/pond`): one row per running agent, across all projects (they share the machine and the usage
limit). What runs comes only from the saved queue snapshot of each project (the one source, as in the Queue tab); the
run's stream only adds facts about a row. Read-only; every sentence the page shows is built here or in the modules used.
"""

from __future__ import annotations

from typing import Any

from koi import activities, config as config_mod, feed, glance, queue, run_load, run_signals, run_warnings, streamfile
from koi.store import Store
from koi.web import common
from koi.web.api_activity import _run_stream
from koi.web.common import ApiError

STOPPED = "koi is stopped. Start it with koi up -d."
QUIET = "The pond is quiet: no agent is running."

# (project, run id) -> (stamp of the stream, phase and tokens, signals). A stream grows to megabytes and the page asks
# every few seconds, so it is parsed again only when its size or time changed. Runs that left the pond are dropped.
_parsed: dict[tuple[str, int], tuple[tuple, feed.Feed, dict]] = {}


def pond_view() -> dict:
    """`agents`: those with a warning first, then the longest running. `empty`: the sentence when there is none.
    `notes`: the projects that could not be read."""
    state = common.read_state()
    agents: list[dict] = []
    notes: list[str] = []
    seen: set[tuple[str, int]] = set()
    for name in config_mod.projects():
        try:
            agents += _project_agents(name, state, seen)
        except Exception:  # one broken project must not hide the others
            notes.append(f"koi cannot read the project {name}.")
    for key in list(_parsed):
        if key not in seen:
            _parsed.pop(key, None)
    agents.sort(key=lambda a: (not a["warnings"], a["started_at"] or "9"))
    running = (state.get("supervisor") or {}).get("running")
    return {"agents": agents, "notes": notes, "empty": QUIET if running else STOPPED}


def _project_agents(name: str, state: dict, seen: set) -> list[dict]:
    store = Store(common.load_project(name).db_path)
    rows = (queue.load(store) or {}).get("running") or []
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
