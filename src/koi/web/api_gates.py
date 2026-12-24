"""Approval gates, held tickets and failed deploys in the dashboard (T-466): the Needs you rows and their actions.

A held ticket is answered with the ticket actions `retry` and `done`. Approve and Answer only write gate meta through `koi.gates`; Try again only queues a deploy request and Dismiss only
marks the failure handled (`koi.deploy_jobs`). The running koi does the rest, so no repository is needed here.
"""

from __future__ import annotations

import re
from http import HTTPStatus
from urllib.parse import quote, unquote

from koi import config as config_mod, deploy_jobs, deploys, gates, needs, paths, proof
from koi.board import Board, BrokenTicketError, normalize_id
from koi.store import Store
from koi.web import common
from koi.web.api_needs import Marks
from koi.web.common import ApiError, _iso_local, _text

_GATE_ACTION = re.compile(r"/api/gates/([^/]+)/([^/]+)/(approve|answer)")
_DEPLOY_ACTION = re.compile(r"/api/deploys/([^/]+)/(retry|dismiss)")


def screenshots(project: str, tid: str) -> list[dict]:
    """The images of the newest run that left any, served by the proof route."""
    for run in proof.index(paths.proofs_dir(project) / tid):
        base = f"/api/projects/{quote(project, safe='')}/tickets/{quote(tid, safe='')}/proof/"
        found = [{"name": str(f.get("name") or f.get("stored")), "url": base + quote(str(f["stored"]), safe="")}
                 for f in run["files"] if f.get("kind") == "image"]
        if found:
            return found
    return []


def gate_row(project: str, t) -> dict | None:
    """What the person is asked about ticket `t`; None when it has no open gate."""
    g = gates.open_gate(t)
    if g is None:
        return None
    try:
        shots = screenshots(project, t.id)
    except (OSError, ValueError, KeyError):
        shots = []  # unreadable proof must not hide the question
    return {"project": project, "ticket": t.id, "title": t.title, "id": str(g["id"]),
            "since": _iso_local(str(g.get("asked_at") or "")),
            "checklist": [str(c) for c in g.get("checklist") or []], "shots": shots}


def gate_rows(project: str, tickets) -> list[dict]:
    return [row for t in tickets if (row := gate_row(project, t))]


def hold_rows(cfg, store: Store, tickets) -> list[dict]:
    """Tickets in `needs_human` that no other row covers, and why. `command`: what to run instead, when a retry alone
    is not enough. `finish`: only marking
    it done makes sense (it is merged)."""
    return [{"project": cfg.name, "ticket": n.ticket, "title": n.title, "reason": n.raw["reason"],
             "questions": needs.asked(n.raw["reason"]), "answer": needs.wants_answer(n.raw["reason"]),
             "command": "" if n.chat else n.command, "finish": n.command.startswith("koi done "),
             "since": _iso_local(n.since)}
            for t in tickets if (n := needs.hold(t, cfg, store))]


def deploy_rows(cfg, store: Store) -> list[dict]:
    """The open failures of one project, with what was deployed and the end of its log."""
    out = []
    for item in deploy_jobs.failures(cfg, store):
        state = deploys.load(store, item["id"])
        out.append({"project": cfg.name, "env": item["id"], "result": str(state.get("result") or "no reason recorded"),
                    "what": deploys.label(state.get("sha"), state.get("tag")),
                    "output": str(state.get("output") or ""),  # stored redacted by the running koi
                    "finished": _iso_local(state.get("finished")),
                    "queued": bool(deploys.pending_request(store, item["id"], state))})
    return out


def waiting_counts(cfg, store: Store, tickets) -> dict:
    """The overview's "need you" (every item of `koi todo`), and how many of them are gates and failed deploys."""
    kinds = [n.kind for n in needs.items(cfg, store, tickets)]
    return {"needs_you": len(kinds), "waiting_ok": kinds.count("gate"), "failed_deploys": kinds.count("deploy")}


def gates_view() -> dict:
    """Open gates, held tickets and failed deploys of all projects. An unreadable project does not hide the others."""
    out: dict = {"gates": [], "holds": [], "deploys": []}
    for name in config_mod.projects():
        try:
            cfg = common.load_project(name)
        except Exception:
            continue
        try:
            tickets, store = Board.for_config(cfg).tickets(), Store(cfg.db_path)
            marks = Marks(cfg, store, tickets)
            out["gates"] += [marks.add(r, "gate", r["ticket"], r["id"]) for r in gate_rows(name, tickets)]
            out["holds"] += [marks.add(r, "hold", r["ticket"]) for r in hold_rows(cfg, store, tickets)]
        except Exception:
            pass
        try:
            if cfg.deploy:
                out["deploys"] += [Marks().add(r, "deploy") for r in deploy_rows(cfg, Store(cfg.db_path))]
        except Exception:
            pass
    for key in ("gates", "holds"):
        out[key].sort(key=lambda r: (r["rank"], r["since"] or ""))  # what holds other work, then the longest wait
    return out


def gate_action(method: str, path: str, body: dict) -> dict:
    """POST /api/gates/<ticket>/<gid>/approve|answer {project, text}; /api/deploys/<env>/retry|dismiss {project}."""
    m, d = _GATE_ACTION.fullmatch(path), _DEPLOY_ACTION.fullmatch(path)
    if method != "POST" or not (m or d):
        raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")
    cfg = common.load_project(_text(body, "project"))
    if d:
        return _deploy_action(cfg, unquote(d.group(1)), d.group(2))
    tid, gid, verb = normalize_id(unquote(m.group(1))), unquote(m.group(2)), m.group(3)
    if not re.fullmatch(r"T-\d+", tid):  # before Board.get, which globs on the id
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    board = Board.for_config(cfg)
    try:
        if verb == "approve":
            return {"ok": True, "message": gates.approve(board, tid, gid)}
        return {"ok": True, "message": gates.answer(board, tid, _text(body, "text"), gid)}
    except BrokenTicketError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    except KeyError:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))


def _deploy_action(cfg, env: str, verb: str) -> dict:
    store = Store(cfg.db_path)
    if not any(f["id"] == env for f in deploy_jobs.failures(cfg, store)):
        raise ApiError(HTTPStatus.NOT_FOUND, f"no failed deploy of {env} in {cfg.name}")
    if verb == "dismiss":
        deploy_jobs.dismiss(cfg, store, env)
        return {"ok": True, "message": f"{env} dismissed; nothing was deployed"}
    running = bool(common.read_state().get("supervisor", {}).get("running"))
    try:
        return {"ok": True, "message": deploy_jobs.queue(cfg, store, deploy_jobs.PREFIX + env, running,
                                                         by="you (dashboard)")}
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
