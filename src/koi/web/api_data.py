"""The data agents may use (T-422) in the dashboard: the DATA rows of Needs you and their actions.
Failed fetches of `data.remote` are DATA rows too (T-498); Fetch again only queues a request for the running koi.

Reads only the project Store and config. In the dashboard container host paths do not exist, so sizes are the
ones the engine stored (`koi.data_requests`), and the engine checks every path again before a run.
"""

from __future__ import annotations

import re
from http import HTTPStatus

from koi import data_requests, remote_data, remote_data_jobs, textfmt
from koi.store import Store
from koi.web import common
from koi.web.common import ApiError, _iso_local, _text


def _sized(rows: list[dict]) -> list[dict]:
    return [{**r, "size_text": textfmt.size_text(r["size"]) if r.get("size") is not None else ""} for r in rows]


def _fetch_rows(cfg, store: Store) -> list[dict]:
    """The open failures of `data.remote`; `why` keeps its time token for the browser."""
    out = []
    for f in remote_data_jobs.failures(cfg, store):
        state = remote_data.load(store, f["source"])
        out.append({**f, "ticket": remote_data_jobs.TICKET, "project": cfg.name, "title": "Data for agents",
                    "kind": "data", "item": f["kind"], "finished": _iso_local(f["finished"]),
                    "queued": bool(remote_data.pending_request(store, f["source"], state)),
                    "fetching": state.get("state") == "running"})
    return out


def data_rows(name: str) -> list[dict]:
    """The project's open DATA items as Needs you rows; `item` is `fetch`, `proposal` or `request`."""
    cfg = common.load_project(name)
    store = Store(cfg.db_path)
    state = data_requests.load(store)
    asked = {r["id"]: r for r in state["requests"]}
    out = _fetch_rows(cfg, store)
    for i in data_requests.items(cfg, state):
        r = asked.get(i["id"], {})
        out.append({**i, "project": name, "title": "Data for agents", "kind": "data", "item": i["kind"],
                    "paths": _sized(i["paths"]), "asked_by": r.get("ticket"), "role": r.get("role"),
                    "reason": r.get("why") or ""})
    return out


def data_action(path: str, body: dict) -> dict:
    """POST /api/data/<project>/allow {id, paths?}, /skip {id}, and for a failed fetch /fetch {id}, /dismiss {id}."""
    m = re.fullmatch(r"/api/data/([^/]+)/(allow|skip|fetch|dismiss)", path)
    if not m:
        raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")
    name, verb = m.groups()
    cfg = common.load_project(name)
    store = Store(cfg.db_path)
    try:
        if verb in ("fetch", "dismiss"):
            return _fetch_action(cfg, store, _text(body, "id", 40), verb)
        item = _text(body, "id", 20)
        if verb == "skip":
            data_requests.skip(cfg, store, item)
            return {"ok": True, "message": f"{item} skipped; koi will not ask again"}
        chosen = body.get("paths")
        if chosen is not None and (not isinstance(chosen, list) or not all(isinstance(p, str) for p in chosen)):
            raise ApiError(HTTPStatus.BAD_REQUEST, "paths must be a list of paths")
        picked = data_requests.allow(cfg, store, item, chosen)
        return {"ok": True, "message": f"Allowed: {_count(len(picked))} from the next run"}
    except KeyError as e:  # answered meanwhile in another window or the CLI
        raise ApiError(HTTPStatus.NOT_FOUND, str(e.args[0]) if e.args else "no such item")
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))


def _fetch_action(cfg, store: Store, item: str, verb: str) -> dict:
    failed = remote_data_jobs.find(cfg, store, item)
    if verb == "dismiss":
        remote_data_jobs.dismiss(cfg, store, item)
        return {"ok": True, "message": f"{failed['id']} dismissed; nothing was fetched"}
    running = bool(common.read_state().get("supervisor", {}).get("running"))
    return {"ok": True, "message": remote_data_jobs.queue(cfg, store, remote_data_jobs.PREFIX + failed["source"], running,
                                                          by="you (dashboard)")}


def _count(n: int) -> str:
    return "agents get no data" if not n else f"agents may use {n} path{'s' if n > 1 else ''}"
