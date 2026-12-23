"""Dashboard views and actions for the data agents may use (T-422): DATA rows of Needs you and the settings checklist.

Reads only the project Store and config. In the dashboard container host paths do not exist, so sizes and the detected
list are the ones the engine stored (`koi.data_requests`), and the engine checks every path again before a run.
"""

from __future__ import annotations

import re
from http import HTTPStatus

from koi import data_requests, settings, textfmt
from koi.store import Store
from koi.web import common
from koi.web.common import ApiError, _text


def _sized(rows: list[dict]) -> list[dict]:
    return [{**r, "size_text": textfmt.size_text(r["size"]) if r.get("size") is not None else ""} for r in rows]


def data_rows(name: str) -> list[dict]:
    """The project's open DATA items as Needs you rows; `item` is `proposal` or `request`."""
    cfg = common.load_project(name)
    state = data_requests.load(Store(cfg.db_path))
    asked = {r["id"]: r for r in state["requests"]}
    out = []
    for i in data_requests.items(cfg, state):
        r = asked.get(i["id"], {})
        out.append({**i, "project": name, "title": "Data for agents", "kind": "data", "item": i["kind"],
                    "paths": _sized(i["paths"]), "asked_by": r.get("ticket"), "role": r.get("role"),
                    "reason": r.get("why") or ""})
    return out


def data_view(name: str) -> dict:
    """What agents of one project may use and what koi or agents asked for. `mounts` null = never chosen."""
    cfg = common.load_project(name)
    state = data_requests.load(Store(cfg.db_path))
    return {"project": name, "mounts": cfg.runner.mounts, "rw_allowed": bool(cfg.runner.mounts_rw),
            "set_in_project": settings.resolve(name, "runner.mounts")["set_in_project"],
            "decided": state["decided"], "dismissed": state["dismissed"],
            "proposal": _sized(state["proposal"]),
            "requests": _sized([r for r in state["requests"] if r["status"] == "open"]),
            "checklist": _sized(data_requests.checklist(cfg, state))}


def data_action(method: str, path: str, body: dict) -> dict:
    """POST /api/data/<project>/allow {id, paths?}, /skip {id}, /mounts {mounts: [path or {path, mode}], was?}.
    `was` is the list the person started from: a save on top of another change is refused (409), not merged."""
    m = re.fullmatch(r"/api/data/([^/]+)/(allow|skip|mounts)", path)
    if not m or method != "POST":
        raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")
    name, verb = m.groups()
    cfg = common.load_project(name)
    store = Store(cfg.db_path)
    try:
        if verb == "mounts":
            if "was" in body and body["was"] != cfg.runner.mounts:
                raise ApiError(HTTPStatus.CONFLICT, "the list was changed somewhere else; reload the page and try again")
            value = data_requests.choose(cfg, store, body.get("mounts"))
            return {"ok": True, "message": f"Saved: {_count(len(value))} from the next run", "data": data_view(name)}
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


def _count(n: int) -> str:
    return "agents get no data" if not n else f"agents may use {n} path{'s' if n > 1 else ''}"
