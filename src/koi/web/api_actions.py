"""Dashboard POST actions: tickets, ideas, pause and stop, restart of a run, new projects, the LAN switch and devices."""

from __future__ import annotations

import re
from http import HTTPStatus
from urllib.parse import unquote
from koi import coauthor, devices, ops, person_stop, settings, tool_offer
from koi.board import Board, normalize_id, normalize_kind
from koi.dropped import StillDropped
from koi.store import Store
from koi.supervisor import submit_request
from koi.web import common
from koi.web.common import ApiError, _text
from koi.web.api_activity import resolve_action
from koi.web.api_data import data_action
from koi.web.api_drop import PATH as DROP_PATH, drop_action
from koi.web.api_gates import gate_action
from koi.web.api_kai import open_kai
from koi.web.api_questions import answer_action


def _kind(body: dict, required: bool = False) -> str:
    """`kind` is feature, bug or chore (default feature when absent)."""
    if "kind" not in body and not required:
        return "feature"
    kind = normalize_kind(body.get("kind")) if isinstance(body.get("kind"), str) else None
    if kind is None:
        raise ApiError(HTTPStatus.BAD_REQUEST, "kind must be feature, bug or chore")
    return kind


def _priority(body: dict, required: bool = False) -> int:
    """`priority` must be an integer 1-5; without it the legacy `urgent` flag means 1, else 3."""
    value = body.get("priority")
    if value is None or value == "":
        if required:
            raise ApiError(HTTPStatus.BAD_REQUEST, "priority must be 1-5")
        return 1 if body.get("urgent") else 3
    if isinstance(value, str) and re.fullmatch(r"\d+", value.strip()):
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
        raise ApiError(HTTPStatus.BAD_REQUEST, "priority must be 1-5")
    return value


def _tool_choice(body: dict) -> dict[str, str]:
    """`tool`, `local_model`, `local_url` of a new project; empty when the body names none."""
    try:
        return tool_offer.check_choice(_text(body, "tool", 64, False), _text(body, "local_model", 200, False),
                                       _text(body, "local_url", 500, False))
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e)) from None


def _running(store: Store, run_id: object):
    """The run a button of the page belongs to. The page may be old: 404 without such a run, 400 when it has ended."""
    run = store.run(run_id) if isinstance(run_id, int) and not isinstance(run_id, bool) and run_id < 2**63 else None
    if run is None:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such run")
    if run["status"] != "running":
        raise ApiError(HTTPStatus.BAD_REQUEST, "this run has already ended")
    return run


def _check_stop(cfg, store: Store, board: Board, tid: str, run_id: object) -> None:
    """Stop in the view of a run pauses its ticket, but only for this run: never a later one, nor a ticket that a
    person already paused or closed."""
    t = board.get(tid)
    if _running(store, run_id)["ticket_id"] != t.id:
        raise ApiError(HTTPStatus.NOT_FOUND, "no such run on this ticket")
    if why := person_stop.reason(t, cfg.workflow):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{why} already; koi stops this run")


def restart_run(project: str, run_id: int) -> dict:
    """Ask the supervisor to end this run and start its stage again (`koi.run_control`)."""
    run = _running(Store(common.load_project(project).db_path), run_id)
    if not common.read_state()["supervisor"].get("running"):  # a request that waits could end a later try
        raise ApiError(HTTPStatus.BAD_REQUEST, "koi is stopped: run `koi up -d` on your computer, then try again")
    submit_request("restart_run", project=project, run=run["id"])
    return {"ok": True, "message": f"restarting the {run['role']} on {run['ticket_id']}…"}


def post_action(path: str, body: dict) -> dict:
    if path.startswith("/api/data/"):
        return data_action(path, body)
    if path.startswith("/api/questions/"):
        return answer_action(path, body)
    if path.startswith(("/api/gates/", "/api/deploys/")):
        return gate_action(path, body)
    if path == "/api/kai/open":
        return open_kai()
    m = re.fullmatch(r"/api/projects/([^/]+)/ideas", path)
    if m:
        cfg = common.load_project(m.group(1))
        text = _text(body, "text")
        title, _, rest = text.partition("\n")
        details = "\n".join(x for x in (rest.strip(), _text(body, "details", required=False)) if x) or None
        msg = ops.create_goal(Board.for_config(cfg), title[:120], details or (text if len(title) > 120 else None),
                              _priority(body), kind=_kind(body), requested_by=coauthor.local_identity(cfg.repo))
        return {"ok": True, "message": msg}
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/kind", path)
    if m:
        cfg = common.load_project(m.group(1))
        board = Board.for_config(cfg)
        try:
            t = board.get(normalize_id(m.group(2)))
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        return {"ok": True, "message": ops.set_kind(board, t.id, _kind(body, required=True))}
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/priority", path)
    if m:
        cfg = common.load_project(m.group(1))
        board = Board.for_config(cfg)
        try:
            t = board.get(normalize_id(m.group(2)))
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        priority = _priority(body, required=True)
        if t.status not in ("backlog", "planned"):
            raise ApiError(HTTPStatus.BAD_REQUEST, "priority can only change while a ticket is backlog or planned")
        return {"ok": True, "message": ops.set_priority(board, t.id, priority)}
    m = re.fullmatch(r"/api/projects/([^/]+)/(pause|resume)", path)
    if m:
        cfg = common.load_project(m.group(1))
        store, board = Store(cfg.db_path), Board.for_config(cfg)
        if m.group(2) == "pause":
            return {"ok": True, "message": ops.pause(store, board)}
        return {"ok": True, "message": ops.resume(store, board, force=bool(body.get("force")))}
    m = re.fullmatch(r"/api/actions/([^/]+)/([^/]+)/(resolve|apply)", path)
    if m:
        return resolve_action(unquote(m.group(1)), unquote(m.group(2)), body, apply=m.group(3) == "apply")
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/(retry|pause|resume|done)", path)
    if m:
        cfg = common.load_project(m.group(1))
        store, board = Store(cfg.db_path), Board.for_config(cfg)
        tid, action = normalize_id(m.group(2)), m.group(3)
        try:
            if action == "retry":
                msg = ops.retry(board, tid, note=_text(body, "note", required=False), workflow=cfg.workflow)
            elif action == "pause":
                if "run" in body:
                    _check_stop(cfg, store, board, tid, body["run"])
                msg = ops.pause(store, board, tid)
            elif action == "resume":
                msg = ops.resume(store, board, tid, workflow=cfg.workflow)
            else:
                msg = ops.set_status(board, tid, "done", "marked done in the dashboard")
            if action in ("pause", "done"):
                koi_runs = bool(common.read_state()["supervisor"].get("running"))
                msg += person_stop.notice(cfg, store, board, tid, koi_runs)
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        except StillDropped as e:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(e)) from None
        return {"ok": True, "message": msg}
    if m := re.fullmatch(r"/api/projects/([^/]+)/runs/(\d{1,18})/restart", path):
        return restart_run(m.group(1), int(m.group(2)))
    if m := DROP_PATH.fullmatch(path):
        return drop_action(m.group(1), m.group(2), m.group(3), body)
    m = re.fullmatch(r"/api/projects/([^/]+)/stop", path)
    if m:
        common.load_project(m.group(1))
        submit_request("stop_runs", project=m.group(1))
        return {"ok": True, "message": "stopping runs… (the supervisor does this within a few seconds)"}
    if path == "/api/lan":
        return set_lan(body)
    if path == "/api/stop":
        submit_request("stop_runs")
        return {"ok": True, "message": "stopping all runs…"}
    if path == "/api/projects":
        mode = body.get("mode")
        if mode == "new":
            name = _text(body, "name", 64)
            setup = body.get("setup") is True  # kAI opens a setup chat, which needs the idea
            path = submit_request("new_project", name=name, idea=_text(body, "idea", required=setup), setup=setup,
                                  auto_merge=bool(body.get("auto_merge", True)), ticket_kind=_kind(body),
                                  **_tool_choice(body))
            runs = common.read_state()["supervisor"].get("running")
            return {"ok": True, "request": path.name, "message": f"creating {name}… it appears here in a few seconds"
                    if runs else f"koi is stopped: run `koi up -d` on your computer, then it creates {name}"}
        raise ApiError(HTTPStatus.BAD_REQUEST, "mode must be 'new'; add an existing repository with `koi project add PATH`")
    raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")


def set_lan(body: dict) -> dict:
    """POST /api/lan {on: true|false}: the Phone dialog's switch, the one setting the dashboard writes."""
    on = body.get("on")
    if not isinstance(on, bool):
        raise ApiError(HTTPStatus.BAD_REQUEST, "on must be true or false")
    changed = bool(settings.apply_changes("global", None, {"dashboard_lan": on}))
    return {"ok": True, "restart_needed": changed}


def device_action(path: str) -> dict:
    """Local-port device endpoints (the LAN port refuses them before getting here)."""
    if path == "/api/devices/pair-code":
        return {"code": devices.new_pairing_code(300), "expires_in": 300}
    if path == "/api/devices/revoke-all":
        return {"ok": True, "revoked": devices.revoke_all()}
    m = re.fullmatch(r"/api/devices/([0-9a-f]+)/revoke", path)
    if m:
        if not devices.revoke(m.group(1)):
            raise ApiError(HTTPStatus.NOT_FOUND, "no such device")
        return {"ok": True}
    raise ApiError(HTTPStatus.NOT_FOUND, "not found")
