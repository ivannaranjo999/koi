"""Dashboard POST actions: tickets, ideas, repo detection, devices (T-352, moved verbatim from server.py)."""

from __future__ import annotations

import re
from http import HTTPStatus
from pathlib import Path
from urllib.parse import unquote
from koi import coauthor, devices, detect as detect_mod, ops, person_stop, tool_offer
from koi.board import Board, normalize_id, normalize_kind
from koi.store import Store
from koi.supervisor import submit_request
from koi.web import common
from koi.web.common import ApiError, _text
from koi.web.api_activity import resolve_action, run_job
from koi.web.api_data import data_action
from koi.web.api_gates import gate_action
from koi.web.api_kai import open_kai
from koi.web.api_mcp import mcp_action
from koi.web.api_questions import answer_action
from koi.web.api_settings import save_settings, save_skill_role
from koi.web.api_workflow import reset_role, save_role, save_workflow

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
    """`tool`, `local_model`, `local_url` of a new or added project; empty when the body names none."""
    try:
        return tool_offer.check_choice(_text(body, "tool", 64, False), _text(body, "local_model", 200, False),
                                       _text(body, "local_url", 500, False))
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e)) from None


def post_action(path: str, body: dict, method: str = "POST") -> dict:
    if path == "/api/mcp" or path.startswith("/api/mcp/"):
        return mcp_action(method, path, body)
    if path.startswith("/api/data/"):
        return data_action(method, path, body)
    if path.startswith("/api/questions/"):
        return answer_action(method, path, body)
    if path.startswith(("/api/gates/", "/api/deploys/")):
        return gate_action(method, path, body)
    if path == "/api/kai/open" and method == "POST":
        return open_kai()
    m = re.fullmatch(r"/api/projects/([^/]+)/jobs/([^/]+)/run", path)
    if m:
        return run_job(m.group(1), unquote(m.group(2)))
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
                msg = ops.pause(store, board, tid)
            elif action == "resume":
                msg = ops.resume(store, board, tid)
            else:
                msg = ops.set_status(board, tid, "done", "marked done in the dashboard")
            if action in ("pause", "done"):
                koi_runs = bool(common.read_state()["supervisor"].get("running"))
                msg += person_stop.notice(cfg, store, board, tid, koi_runs)
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        return {"ok": True, "message": msg}
    m = re.fullmatch(r"/api/projects/([^/]+)/release", path)
    if m:
        common.load_project(m.group(1))
        version = _text(body, "version", 32, required=False)
        if version and not re.fullmatch(r"v?\d+\.\d+\.\d+", version):
            raise ApiError(HTTPStatus.BAD_REQUEST, "version must look like 1.2.3")
        submit_request("release", project=m.group(1), version=version)
        return {"ok": True, "message": "releasing… (the result appears here in a few seconds)"}
    m = re.fullmatch(r"/api/projects/([^/]+)/stop", path)
    if m:
        common.load_project(m.group(1))
        submit_request("stop_runs", project=m.group(1))
        return {"ok": True, "message": "stopping runs… (the supervisor does this within a few seconds)"}
    m = re.fullmatch(r"/api/projects/([^/]+)/workflow", path)
    if m:
        return save_workflow(m.group(1), body)
    m = re.fullmatch(r"/api/projects/([^/]+)/roles/([^/]+)(/reset)?", path)
    if m:
        if m.group(3):
            return reset_role(m.group(1), unquote(m.group(2)))
        return save_role(m.group(1), unquote(m.group(2)), body)
    if path == "/api/skills/roles":
        return save_skill_role(None, body)
    m = re.fullmatch(r"/api/projects/([^/]+)/skills/roles", path)
    if m:
        return save_skill_role(m.group(1), body)
    if path == "/api/settings":
        return save_settings(None, body)
    m = re.fullmatch(r"/api/projects/([^/]+)/settings", path)
    if m:
        return save_settings(m.group(1), body)
    if path == "/api/stop":
        submit_request("stop_runs")
        return {"ok": True, "message": "stopping all runs…"}
    if path == "/api/detect":
        return detect_repo(_text(body, "repo", 500))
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
        if mode == "add":
            extra = {k: _text(body, k, n, False) for k, n in
                     (("verify", 500), ("base_branch", 100), ("work_branch", 100), ("runner", 10))}
            if extra["runner"] not in (None, "docker", "local"):
                raise ApiError(HTTPStatus.BAD_REQUEST, "runner must be 'docker' or 'local'")
            for k in ("base_branch", "work_branch"):
                v = extra[k]
                if v and (not re.fullmatch(r"[A-Za-z0-9._/-]+", v) or v.startswith("-") or ".." in v):
                    raise ApiError(HTTPStatus.BAD_REQUEST, f"{k} is not a valid git branch name")
            submit_request("add_project", repo=_text(body, "repo", 500), name=_text(body, "name", 64, False),
                           auto_merge=bool(body.get("auto_merge", False)),
                           **{k: v for k, v in extra.items() if v}, **_tool_choice(body))
            return {"ok": True, "message": "adding the project…"}
        raise ApiError(HTTPStatus.BAD_REQUEST, "mode must be 'new' or 'add'")
    raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")


def detect_repo(repo: str) -> dict:
    """What koi detects for a repo path; `{"error": ...}` when it is not a readable git repo (the UI then adds plainly)."""
    try:
        path = Path(repo).expanduser()
        if not (path / ".git").exists():
            return {"error": f"{path} is not a git repository (or not visible to the dashboard)"}
        return detect_mod.detect(path).to_dict()
    except OSError as e:
        return {"error": f"cannot read {repo}: {e.strerror or e}"}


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
