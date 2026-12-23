"""Fetches of `data.remote` seen as jobs (`data-<source>`): list rows, history, "fetch it" requests and open failures (T-498).

Only reads the state `koi.remote_data` keeps and queues requests: the running koi does the fetching, so nothing here
starts a process. An open failure is a row of the pseudo ticket `DATA` with the id `F-<source>`, beside the rows of
`koi.data_requests`.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from koi import remote_data
from koi.data_requests import TICKET
from koi.remote_data_config import KEY, RemoteData
from koi.store import Store

PREFIX = "data-"
_ITEM = "F-"


def is_fetch(name: str | None) -> bool:
    return (name or "").startswith(PREFIX)


def item_id(source: str) -> str:
    return _ITEM + source


def source(cfg, name: str) -> RemoteData:
    """The source behind `data-<source>`; ValueError when the project has none of that name."""
    found = cfg.remote_data.get(name[len(PREFIX):])
    if found is None:
        have = f"data sources: {', '.join(cfg.remote_data)}" if cfg.remote_data else f"this project has no {KEY}"
        raise ValueError(f"unknown data source {name[len(PREFIX):]!r} ({have})")
    return found


def _next_run(src: RemoteData, state: dict) -> str | None:
    if state.get("state") == "running" or not state.get("started"):
        return None
    return (dt.datetime.fromisoformat(state["started"]) + dt.timedelta(hours=src.every_hours)).isoformat()


def rows(cfg, store: Store) -> list[dict]:
    """One row per source, with the keys of `routines.overview`."""
    out = []
    for src in cfg.remote_data.values():
        state = remote_data.load(store, src.name)
        status, result = state.get("state"), state.get("result") or None
        ok = {"ok": True, "failed": False}.get(status)
        out.append({
            "name": PREFIX + src.name, "title": f"Fetch data {src.name}", "kind": "data",
            "schedule": "every hour" if src.every_hours == 1 else f"every {src.every_hours} hours",
            "enabled": True, "reason": f"on: {KEY}.{src.name}", "setting": None, "running": status == "running",
            "last_run": state.get("started"), "next_run": _next_run(src, state),
            "last_result": result, "last_ok": ok, "last_error": result if ok is False else None,
            "duration_s": state.get("duration_s"), "runnable": True,
            "chip": "failing" if remote_data.open_failure(store, src.name, state) else "ok"})
    return out


def history(cfg, store: Store, name: str, limit: int = 20) -> list[dict]:
    """Newest first: the results of one source, without the end of the log."""
    prefix = f"{source(cfg, name).name}:"
    found = store.db.execute(
        "SELECT ts, kind, message FROM events WHERE kind IN ('remote_data', 'remote_data_error') "
        "AND substr(message, 1, ?) = ? ORDER BY id DESC LIMIT ?", (len(prefix), prefix, max(1, int(limit)))).fetchall()
    return [{"ts": r[0], "kind": r[1], "message": r[2].splitlines()[0]} for r in found]


def queue(cfg, store: Store, name: str, running: bool, by: str = "you") -> str:
    """Ask the running koi for one fetch; ValueError when one already runs or waits."""
    src = source(cfg, name)
    state = remote_data.load(store, src.name)
    if state.get("state") == "running" and running:
        raise ValueError(f"{name} is already running")
    if remote_data.pending_request(store, src.name, state):
        raise ValueError(f"{name} is already queued")
    remote_data.request(store, src.name, by)
    return f"{name} queued: koi fetches it within seconds, or after the fetch that runs now" if running else \
        f"{name} queued; koi is not running: it fetches when koi starts"


# ------------------------------------------------------------------ Needs you
def failures(cfg, store: Store) -> list[dict]:
    """Needs you rows (shaped like human actions, plus `source`, `output`, `finished` and `fetched`) for the open failures.
    `why` carries a time token."""
    out = []
    for src in cfg.remote_data.values():
        state = remote_data.load(store, src.name)
        found = remote_data.open_failure(store, src.name, state)
        if found:
            out.append({"id": item_id(src.name), "kind": "fetch", "source": src.name, "blocking": False,
                        "what": f"fetching {src.name} failed: {found.get('result') or 'no reason recorded'}",
                        "why": remote_data.kept_text(state), "how": f"koi job run {PREFIX}{src.name}",
                        "output": found.get("output") or "", "finished": found.get("finished"),
                        "fetched": state.get("fetched")})
    return out


def todo_rows(cfg, store: Store) -> list[tuple[SimpleNamespace, dict]]:
    """The failures shaped like `ops.open_human_actions`: (ticket, action)."""
    return [(SimpleNamespace(id=TICKET), f) for f in failures(cfg, store)]


def find(cfg, store: Store, item: str) -> dict:
    """The open failure with this id (`F-<source>`, any case). KeyError when there is none."""
    for f in failures(cfg, store):
        if f["id"].upper() == item.upper():
            return f
    raise KeyError(f"no failed fetch {item!r} on {TICKET}")


def dismiss(cfg, store: Store, item: str) -> None:
    """A person saw the failure; it stays hidden until a later fetch fails. KeyError when there is none."""
    found = find(cfg, store, item)
    remote_data.dismiss(store, found["source"], found)
