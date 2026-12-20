"""koi dashboard: a small JSON API plus one static page. Standard library only.

Reads ~/.koi directly (board files, SQLite, run transcripts, state.json written by the supervisor).
Actions that only touch ~/.koi (ideas, pause/resume, retry) happen here. Actions that need the
host (new projects, stopping containers) are queued as requests for the supervisor.

Security: meant to listen on localhost only. Every POST must carry the per-start token that is
embedded in the page (X-Koi-Token), so other sites in your browser can't drive it.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from koi.web import assets
from koi.web.common import ApiError, STATIC, _iso_local, _now, _part, _pid_alive, _text, load_project, read_state  # noqa: F401 (re-exported)
from koi.web.api_board import COLUMN_LABELS, DISK_TTL, MERGE_STAGE_LABELS, _clock, _disk_cache, _disk_lock, _paused_digest, _tree_bytes, _waiting_ids, blocked_info, blocked_reason, board_columns, broken_row, disk_usage, merge_stage, overview, project_detail, project_summary, release_info, role_tag, run_row, ticket_detail, ticket_row  # noqa: F401 (re-exported)
from koi.web.api_activity import MAX_SHOTS, SHOT_TYPES, _jobs_engine, _read_snapshot, _shots_dir, actions_view, commit_detail, decisions_view, history, jobs_view, models_view, overhead_view, resolve_action, run_job, shot_file, shots, sweeps_view, transcript  # noqa: F401 (re-exported)
from koi.workflow import Workflow
from koi import __version__, autoideas, executors, lifecycle, coauthor, devices, lan as lan_mod, human_actions, config as config_mod, prompts, workflow as workflow_mod, depgraph, detect as detect_mod, gitops, modelstats, overhead, ops, pause as pause_mod, paths, settings as settings_mod, mcp as mcp_mod, mcp_cli, skills as skills_mod, yamledit
from koi.board import Board, BrokenTicketError, normalize_id, normalize_kind
from koi.store import Store
from koi.supervisor import requests_dir, state_path, submit_request
from koi.transcript import render

MAX_BODY = 64 * 1024
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}  # blocks DNS-rebinding pages from reading the API




# ------------------------------------------------------------------ data layer




















































def queue_view(project: str | None) -> dict:
    """The project's saved queue snapshot (None before its first tick)."""
    from koi import queue as queue_mod

    if not project:
        names = config_mod.projects()
        if len(names) != 1:
            raise ApiError(400, "project is required")
        project = names[0]
    return {"queue": queue_mod.load(Store(load_project(project).db_path))}






























# ------------------------------------------------------------------- actions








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


def post_action(path: str, body: dict, method: str = "POST") -> dict:
    if path == "/api/mcp" or path.startswith("/api/mcp/"):
        return mcp_action(method, path, body)
    m = re.fullmatch(r"/api/projects/([^/]+)/jobs/([^/]+)/run", path)
    if m:
        return run_job(m.group(1), unquote(m.group(2)))
    m = re.fullmatch(r"/api/projects/([^/]+)/ideas", path)
    if m:
        cfg = load_project(m.group(1))
        text = _text(body, "text")
        title, _, rest = text.partition("\n")
        details = "\n".join(x for x in (rest.strip(), _text(body, "details", required=False)) if x) or None
        msg = ops.create_goal(Board.for_config(cfg), title[:120], details or (text if len(title) > 120 else None),
                              _priority(body), kind=_kind(body), requested_by=coauthor.local_identity(cfg.repo))
        return {"ok": True, "message": msg}
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/kind", path)
    if m:
        cfg = load_project(m.group(1))
        board = Board.for_config(cfg)
        try:
            t = board.get(normalize_id(m.group(2)))
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        return {"ok": True, "message": ops.set_kind(board, t.id, _kind(body, required=True))}
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/priority", path)
    if m:
        cfg = load_project(m.group(1))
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
        cfg = load_project(m.group(1))
        store, board = Store(cfg.db_path), Board.for_config(cfg)
        if m.group(2) == "pause":
            return {"ok": True, "message": ops.pause(store, board)}
        return {"ok": True, "message": ops.resume(store, board, force=bool(body.get("force")))}
    m = re.fullmatch(r"/api/actions/([^/]+)/([^/]+)/(resolve|apply)", path)
    if m:
        return resolve_action(unquote(m.group(1)), unquote(m.group(2)), body, apply=m.group(3) == "apply")
    m = re.fullmatch(r"/api/projects/([^/]+)/tickets/([^/]+)/(retry|pause|resume|done)", path)
    if m:
        cfg = load_project(m.group(1))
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
        except KeyError:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such ticket")
        return {"ok": True, "message": msg}
    m = re.fullmatch(r"/api/projects/([^/]+)/release", path)
    if m:
        load_project(m.group(1))
        version = _text(body, "version", 32, required=False)
        if version and not re.fullmatch(r"v?\d+\.\d+\.\d+", version):
            raise ApiError(HTTPStatus.BAD_REQUEST, "version must look like 1.2.3")
        submit_request("release", project=m.group(1), version=version)
        return {"ok": True, "message": "releasing… (the result appears here in a few seconds)"}
    m = re.fullmatch(r"/api/projects/([^/]+)/stop", path)
    if m:
        load_project(m.group(1))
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
            submit_request("new_project", name=name, idea=_text(body, "idea", required=False),
                           auto_merge=bool(body.get("auto_merge", True)), ticket_kind=_kind(body))
            return {"ok": True, "message": f"creating {name}… it appears here in a few seconds"}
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
                           **{k: v for k, v in extra.items() if v})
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


# --------------------------------------------------------------------- settings
RESTART_COMMAND = "koi down && koi up"


class SettingsError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


def _settings_target(project: str | None) -> tuple[str, str | None, str]:
    """(scope, project name, secret scope). Raises ApiError 404 for an unknown project."""
    if project is None:
        return "global", None, "secret_shared"
    load_project(project)
    return "project", project, "secret_project"


def _settings_for(project: str | None) -> list[settings_mod.Setting]:
    scope, _, secret_scope = _settings_target(project)
    return [s for s in settings_mod.all_settings()
            if (s.scope == secret_scope if s.secret else s.scope == scope or (project is None and settings_mod.machine_wide_ok(s)))]


def _scope_of(s: settings_mod.Setting, project: str | None) -> str:
    """The settings scope a row of this page is stored in (machine-wide page: project keys are `defaults`)."""
    scope, _, secret_scope = _settings_target(project)
    if s.secret:
        return secret_scope
    return "global_default" if project is None and s.scope == "project" else scope


def settings_view(project: str | None) -> dict:
    """The settings schema of one scope with current values. Secrets: only {secret, set}, never a value."""
    scope, name, secret_scope = _settings_target(project)
    items = []
    for s in _settings_for(project):
        row_scope = _scope_of(s, project)
        cur = settings_mod.get(row_scope, name, s.key)
        item = {"key": s.key, "label": s.label, "applies_to": s.applies_to, "type": s.type, "group": s.group, "help": s.help, "restart": s.restart,
                "secret": s.secret, "choices": list(s.choices), "min": s.min, "max": s.max,
                "nullable": s.nullable, "family": s.family}
        if s.secret:
            item["set"] = bool(cur["set"])
        else:
            item.update(default=s.default, value=cur["value"], is_default=cur["is_default"], set=cur["set"])
            if project is not None and s.scope == "project":
                r = settings_mod.resolve(name, s.key)
                item.update(value=r["value"], is_default=r["origin"] == "built-in default", origin=r["origin"],
                            machine_value=r["machine_value"], set_in_project=r["set_in_project"],
                            set_in_machine=r["set_in_machine"], machine_wide_ok=settings_mod.machine_wide_ok(s))
            elif project is None:
                item["origin"] = "machine-wide" if cur["set"] else "built-in default"
                if row_scope == "global_default":
                    item["scope"] = "global_default"
                    item["overridden_by"] = settings_mod.overrides(s.key)
        items.append(item)
    out = {"scope": scope, "project": name, "restart_command": RESTART_COMMAND,
           "groups": [{"id": g, "help": h} for g, h in settings_mod.GROUPS.items()], "settings": items}
    if name:
        out["billing_mode"] = settings_mod.get("project", name, "billing.mode")["value"]
        out["machine"] = _machine_items()
    return out


def _machine_items() -> list[dict]:
    """Machine-wide values for the project page: read-only, never secrets (edit them in the machine-wide scope)."""
    rows = []
    for s in settings_mod.all_settings():
        if s.scope != "global" or s.secret:
            continue
        cur = settings_mod.get("global", None, s.key)
        rows.append({"key": s.key, "label": s.label, "group": s.group, "help": s.help, "type": s.type,
                     "value": cur["value"], "is_default": cur["is_default"], "restart": s.restart,
                     "readonly": s.restart})
    return rows


def save_settings(project: str | None, body: dict) -> dict:
    """POST body {changes: {key: value}, reset: [keys]}. 400 {errors: {key: message}} when any value is bad."""
    scope, name, secret_scope = _settings_target(project)
    changes, reset = body.get("changes", {}), body.get("reset", [])
    if not isinstance(changes, dict) or not isinstance(reset, list) or not all(isinstance(k, str) for k in reset):
        raise ApiError(HTTPStatus.BAD_REQUEST, "changes must be an object and reset a list of keys")
    known = {s.key: s for s in _settings_for(project)}
    plan: dict = {}
    errors: dict[str, str] = {}
    for key in reset:
        if key in known:
            plan[key] = settings_mod.RESET
        else:
            errors[key] = f"{key}: not a setting of this scope"
    for key, raw in changes.items():
        s = known.get(key)
        if s is None:
            errors[key] = f"{key}: not a setting of this scope"
        elif key in plan:
            errors[key] = f"{key}: cannot be changed and reset at once"
        elif s.secret and raw == "":
            plan[key] = settings_mod.RESET  # an empty secret clears it
        else:
            try:
                settings_mod.validate(s, settings_mod.parse(s, raw))
                plan[key] = raw
            except ValueError as e:
                msg = str(e)
                errors[key] = f"{key}: invalid secret" if s.secret and isinstance(raw, str) and raw in msg else msg
    if errors:
        raise SettingsError(errors)
    by_scope: dict[str, dict] = {}
    for key, value in plan.items():
        by_scope.setdefault(_scope_of(known[key], project), {})[key] = value
    written = False
    try:
        for sc, ch in by_scope.items():
            written = bool(settings_mod.apply_changes(sc, name, ch)) or written
    except ValueError as e:  # the whole file would not load (apply_changes writes nothing then)
        raise SettingsError({"_": str(e)})
    restart = [k for k in plan if known[k].restart] if written else []
    return {"ok": True, "changed": written, "restart_needed": restart, "restart_command": RESTART_COMMAND,
            "settings": settings_view(project)}


# --------------------------------------------------------------------- Skills (T-245)
def _role_map(value: Any) -> dict[str, list[str]]:
    """A `skills.roles` value as {role: [names]} (entries that are not lists are ignored)."""
    if not isinstance(value, dict):
        return {}
    return {str(r): list(n) for r, n in value.items() if isinstance(n, list)}


def _skills_project(name: str | None) -> None:
    """404 for an unknown project. Unlike load_project this does not validate the whole config: a stale skill name
    in it is exactly what the Skills section has to show and fix."""
    if name is not None and (not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name) or not config_mod.exists(name)):
        raise ApiError(HTTPStatus.NOT_FOUND, "no such project")


def save_skill_role(project: str | None, body: dict) -> dict:
    """POST {role, skills}: set one role's list at this scope (machine-wide, or the project); `skills: []` = none.
    POST {role, clear: true}: drop this scope's list for the role (a project then follows the machine-wide one).
    Writes only that key, comments kept, checked like the file loader: the same as `koi skills assign`."""
    _skills_project(project)
    role = body.get("role")
    if not isinstance(role, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "role must be a role name")
    try:
        prompts.check_role_name(role)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    clear = body.get("clear") is True
    names = body.get("skills")  # a body with neither `skills` nor `clear` is refused, never read as a clear
    if not clear:
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise ApiError(HTTPStatus.BAD_REQUEST, "skills must be a list of skill names")
        errs = skills_mod.check_names(f"skills.roles.{role}", list(dict.fromkeys(names)))
        if errs:
            raise ApiError(HTTPStatus.BAD_REQUEST, "; ".join(errs))
    scope, pname = ("project", project) if project is not None else ("global_default", None)
    path = _SKILL_ROLES_PATH[scope]
    try:
        text = settings_mod._read(scope, pname)
        present, cur = settings_mod.read_path(scope, pname, path)
        if clear:
            new = text if not (present and isinstance(cur, dict) and role in cur) else \
                settings_mod._prune_empty(yamledit.delete_key(text, [*path, role]), path)
        else:
            new = yamledit.set_value(text, [*path, role], list(dict.fromkeys(names)))
        settings_mod.check_text(scope, pname, new)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    changed = new != text
    if changed:
        settings_mod.write_file(scope, pname, new)
    return {"ok": True, "changed": changed, **skills_view(project)}


_SKILL_ROLES_PATH = {"global_default": ["defaults", "skills", "roles"], "project": ["skills", "roles"]}


def skills_view(project: str | None) -> dict:
    """Skills and their role assignment for one scope: machine-wide (`defaults:`), or a project whose list for a role
    replaces the machine-wide one. Read-only: a save goes through the settings endpoint for `skills.roles`
    (the whole map of this scope). File add/remove stays in the CLI."""
    _skills_project(project)
    known = skills_mod.discover()
    machine_cur = settings_mod.get("global_default", None, "skills.roles")
    machine_own = _role_map(machine_cur["value"]) if machine_cur["set"] else {}
    # What runs get machine-wide: the bundled default per role (as config._build_skills), then the file's roles.
    machine_effective = {**config_mod.default_skill_roles(known), **machine_own}
    if project is None:
        own = machine_own
        effective = machine_effective
        inherited: dict[str, list[str]] = {}
    else:
        proj_cur = settings_mod.get("project", project, "skills.roles")
        own = _role_map(proj_cur["value"]) if proj_cur["set"] else {}
        inherited = machine_effective
        effective = {**inherited, **own}
    names = set(prompts.builtin_roles()) | set(effective) | set(own)
    if project is not None:
        names |= {n for n, _ in prompts.list_roles(paths.project_roles_dir(project))}
    roles = [{"name": r, "skills": list(effective.get(r, [])), "set_here": r in own,
              "inherited": list(inherited.get(r, [])) if project is not None else None}
             for r in sorted(names)]
    skills = []
    for s in sorted(known.values(), key=lambda x: x.name):
        md = s.path / "SKILL.md"
        skills.append({"name": s.name, "source": s.source, "description": s.description,
                       "approx_tokens": (md.stat().st_size // 4) if md.is_file() else 0})
    user = skills_mod.user_dir()
    problems = []
    if user.is_dir():
        for folder in sorted(user.iterdir()):
            if folder.name.startswith(".") or not folder.is_dir():
                continue
            problems += skills_mod.problems(folder)
    assigned = {n for lst in effective.values() for n in lst}
    return {"scope": "project" if project is not None else "global", "project": project, "skills": skills,
            "roles": roles, "own": own, "unknown": sorted(assigned - set(known)), "problems": problems}


# --------------------------------------------------------------------- MCP servers (T-194)
_MCP_FIELDS = ("transport", "command", "args", "url", "env", "secret_env", "headers", "secret_headers", "description",
               "enabled", "writes_outside_repo")


def _mcp_scope(project) -> tuple[str, str | None]:
    if project in (None, ""):
        return "global_default", None
    if not isinstance(project, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "project must be a project name")
    load_project(project)
    return "project", project


def _mcp_own(scope: str, pname: str | None) -> dict:
    return mcp_cli._own(scope, pname)


def _mcp_write(scope: str, pname: str | None, path: list[str], value=None, delete: bool = False, drop=()) -> None:
    """Like `koi mcp`'s writer: comments kept, the whole file must still load; errors are 400 (no printing)."""
    old = settings_mod._read(scope, pname)
    new = old
    if delete:
        new = settings_mod._prune_empty(yamledit.delete_key(new, path), path[:-1])
    else:
        for k in drop:
            new = yamledit.delete_key(new, [*path, k])
        for p, v in mcp_cli._leaves(path, value):
            new = yamledit.set_value(new, p, v)
    if new == old:
        return
    try:
        settings_mod.check_text(scope, pname, new)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    settings_mod.write_file(scope, pname, new)


def _mcp_secrets(scope: str, pname: str | None, d: dict, values) -> None:
    """Write the given secret values to the env file (mode 600). Only names the definition declares are accepted."""
    if values in (None, {}):
        return
    if not isinstance(values, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
        raise ApiError(HTTPStatus.BAD_REQUEST, "secrets must be an object of variable name to text value")
    declared = mcp_cli._secret_vars(d)
    bad = [k for k in values if k not in declared]
    if bad:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"secrets: {', '.join(bad)} not declared in secret_env / secret_headers")
    sc, n = mcp_cli._secret_files(scope, pname)
    text = settings_mod._read(sc, n)
    changed = False
    for var, value in values.items():
        if not value:
            continue  # empty = leave as is
        try:
            text = yamledit.env_set(text, var, value)
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"{var}: this value cannot be stored")
        changed = True
    if changed:
        settings_mod.write_file(sc, n, text)


def mcp_view(project: str | None) -> dict:
    """Servers (secrets as {name, set}) and, for a project, its stages with their MCP assignments. Never a secret value."""
    scope, pname = _mcp_scope(project)
    mine = {"machine-wide": _mcp_own("global_default", None)}
    if pname:
        mine["project"] = _mcp_own("project", pname)
    eff = mcp_cli._effective(pname)
    servers = []
    for name in sorted(eff):
        item: dict = {"name": name, "origin": [k for k, v in mine.items() if name in v]}
        try:
            s = mcp_mod.validate_server(name, eff[name])
        except ValueError as e:
            servers.append({**item, "valid": False, "error": str(e), "enabled": False})
            continue
        servers.append({**item, "valid": True, "transport": s.transport, "command": s.command, "args": s.args,
                        "url": s.url, "env": s.env, "headers": s.headers, "description": s.description,
                        "enabled": s.enabled, "writes_outside_repo": s.writes_outside_repo,
                        "approved_stages": s.approved_stages,
                        "secret_env": [{"name": v, "set": mcp_cli._secret_is_set(pname, v)} for v in s.secret_env],
                        "secret_headers": [{"header": h, "name": v, "set": mcp_cli._secret_is_set(pname, v)}
                                           for h, v in s.secret_headers.items()]})
    stages = []
    if pname:
        wf, _ = mcp_cli._workflow(pname)
        for st in wf.stages:
            stages.append({"id": st.id, "servers": [{"server": u.server, "allow": u.allow, "deny": u.deny}
                                                    for u in mcp_mod.parse_uses(st.id, st.mcp)]})
    return {"scope": scope, "project": pname, "servers": servers, "stages": stages}


def _mcp_definition(body: dict, base: dict | None) -> dict:
    if "approved_stages" in body:
        raise ApiError(HTTPStatus.BAD_REQUEST, "approved_stages cannot be set here: approve a stage when assigning it")
    d = dict(base or {})
    for k in _MCP_FIELDS:
        if k in body:
            if body[k] is None:
                d.pop(k, None)
            else:
                d[k] = body[k]
    if d.get("writes_outside_repo") is False:
        d.pop("approved_stages", None)
    if "transport" not in d and d.get("url"):
        d["transport"] = "http"
    return d


def _mcp_validated(name: str, d: dict) -> dict:
    try:
        mcp_mod.validate_server(name, d)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    return d


def _mcp_users(name: str, pname: str) -> list[str]:
    return mcp_cli._users(name, pname)


def _mcp_assign(body: dict) -> dict:
    pname = body.get("project")
    if not isinstance(pname, str) or not pname:
        raise ApiError(HTTPStatus.BAD_REQUEST, "assign needs a project (stages belong to its workflow)")
    load_project(pname)
    stage_id, items = body.get("stage"), body.get("servers", [])
    if not isinstance(stage_id, str) or not isinstance(items, list):
        raise ApiError(HTTPStatus.BAD_REQUEST, "stage must be a stage id and servers a list")
    wf, raw = mcp_cli._workflow(pname)
    if stage_id not in wf.ids:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"unknown stage {stage_id!r} (stages: {', '.join(wf.ids)})")
    try:
        uses = mcp_mod.parse_uses(stage_id, items)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    for u in uses:
        for fld in (u.allow, u.deny):
            if not isinstance(fld, list) or not all(isinstance(t, str) and mcp_mod.TOOL_RE.match(t) for t in fld):
                raise ApiError(HTTPStatus.BAD_REQUEST, f"{u.server}: allow and deny must be lists of tool names")
    if len({u.server for u in uses}) != len(uses):
        raise ApiError(HTTPStatus.BAD_REQUEST, "a server can be listed once per stage")
    eff = mcp_cli._effective(pname)
    unknown = [u.server for u in uses if u.server not in eff]
    if unknown:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"unknown server(s): {', '.join(unknown)}")
    need = [u.server for u in uses
            if eff[u.server].get("writes_outside_repo") and stage_id not in (eff[u.server].get("approved_stages") or [])]
    if need and body.get("approve") is not True:
        raise ApiError(HTTPStatus.FORBIDDEN, f"{', '.join(need)} can write outside the repository: a person must "
                       f"approve it for stage {stage_id!r} (send \"approve\": true). Nothing was changed.")
    stages = mcp_cli._materialize(wf, raw)
    st = next(s for s in stages if str(s["id"]) == stage_id)
    new_items = []
    for u in uses:
        if u.allow or u.deny:
            new_items.append({"server": u.server, **({"allow": u.allow} if u.allow else {}),
                              **({"deny": u.deny} if u.deny else {})})
        else:
            new_items.append(u.server)
    st["mcp"] = new_items
    if not new_items:
        st.pop("mcp", None)
    text = settings_mod._read("project", pname)
    for n in need:
        cur = list(_mcp_own("project", pname).get(n, {}).get("approved_stages") or eff[n].get("approved_stages") or [])
        text = yamledit.set_value(text, ["mcp", "servers", n, "approved_stages"], [*cur, stage_id])
    try:
        text = settings_mod.block_text("project", pname, "workflow", stages, text=text)
        settings_mod.check_text("project", pname, text)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))
    changed = text != settings_mod.file_for("project", pname).read_text()
    if changed:
        settings_mod.write_file("project", pname, text)
    return {"ok": True, "changed": changed, "approved": need, **mcp_view(pname)}


def mcp_action(method: str, path: str, body: dict) -> dict:
    """Write endpoints of the MCP page. Secret values may arrive in `secrets`; they are written to the env file and
    scrubbed from any error text."""
    sec = body.get("secrets")
    values = [v for v in sec.values() if isinstance(v, str) and v] if isinstance(sec, dict) else []
    try:
        return _mcp_action(method, path, body)
    except ApiError as e:
        msg = str(e)
        for v in values:
            msg = msg.replace(v, "***")
        raise ApiError(e.status, msg) from None
    except ValueError as e:
        msg = str(e)
        for v in values:
            msg = msg.replace(v, "***")
        raise ApiError(HTTPStatus.BAD_REQUEST, msg) from None


def _mcp_action(method: str, path: str, body: dict) -> dict:
    if path == "/api/mcp/assign":
        if method != "PUT":
            raise ApiError(HTTPStatus.METHOD_NOT_ALLOWED, "use PUT /api/mcp/assign")
        return _mcp_assign(body)
    m = re.fullmatch(r"/api/mcp/([^/]+)/(enable|disable)", path)
    if m and method == "POST":
        name, on = unquote(m.group(1)), m.group(2) == "enable"
        scope, pname = _mcp_scope(body.get("project"))
        if name not in _mcp_own(scope, pname):
            if not (pname and name in _mcp_own("global_default", None)):  # a project may override only the flag
                raise ApiError(HTTPStatus.NOT_FOUND, f"no server {name!r}")
        _mcp_write(scope, pname, [*mcp_cli._path(scope), name, "enabled"], on)
        return {"ok": True, **mcp_view(pname)}
    if path == "/api/mcp" and method == "POST":
        scope, pname = _mcp_scope(body.get("project"))
        name = body.get("name")
        if not isinstance(name, str) or name == "assign":
            raise ApiError(HTTPStatus.BAD_REQUEST, "name must be a server name (lowercase letters, digits, - and _)")
        if name in _mcp_own(scope, pname):
            raise ApiError(HTTPStatus.CONFLICT, f"server {name!r} already exists here (edit it instead)")
        d = _mcp_validated(name, _mcp_definition(body, None))
        _mcp_write(scope, pname, [*mcp_cli._path(scope), name], d)
        _mcp_secrets(scope, pname, d, body.get("secrets"))
        return {"ok": True, **mcp_view(pname)}
    m = re.fullmatch(r"/api/mcp/([^/]+)", path)
    if m and method in ("PUT", "DELETE"):
        name = unquote(m.group(1))
        scope, pname = _mcp_scope(body.get("project"))
        own = _mcp_own(scope, pname)
        if name not in own:
            raise ApiError(HTTPStatus.NOT_FOUND, f"no server {name!r} at this level")
        if method == "PUT":
            d = _mcp_validated(name, _mcp_definition(body, own[name]))
            _mcp_write(scope, pname, [*mcp_cli._path(scope), name], d, drop=tuple(k for k in own[name] if k not in d))
            _mcp_secrets(scope, pname, d, body.get("secrets"))
        else:
            for p in ([pname] if pname else config_mod.projects()):
                if pname is None and name in _mcp_own("project", p):
                    continue
                used = _mcp_users(name, p)
                if used:
                    raise ApiError(HTTPStatus.CONFLICT, f"{name} is assigned to stage(s) {', '.join(used)} of project "
                                   f"{p}; unassign first")
            _mcp_write(scope, pname, [*mcp_cli._path(scope), name], delete=True)
        return {"ok": True, **mcp_view(pname)}
    raise ApiError(HTTPStatus.NOT_FOUND, "unknown action")


# --------------------------------------------------------------------- workflow and roles (T-092)
STAGE_KEYS = ("id", "title", "kind", "roles", "model", "tools", "skills", "tool", "command", "max_turns", "on_pass", "on_fail", "max_loops")


def _stage_dict(st) -> dict:
    return {k: getattr(st, k) for k in STAGE_KEYS}


def _workflow_state(name: str) -> tuple[bool, object]:
    try:
        return settings_mod.read_path("project", name, ["workflow"])
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))


LEGEND = {"agent": "an AI works on it", "automatic": "koi does it without AI", "human": "waits for you"}
_AGENT_ONLY = ("roles", "model", "tools", "max_turns")  # `tool`/`command` stay: `planned` carries the build executor (T-094)


def _derived_kind(st, cfg) -> tuple[str, str | None]:
    """(kind, description) as shown. ready_to_merge follows git.auto_merge; display only, never stored."""
    if st.id == "ready_to_merge":
        g = cfg.git
        if g.auto_merge:
            return "automatic", f"Merging into {g.work_branch}: rebase/merge, verify_command, push"
        return "human", "waiting for you to merge the PR"
    return st.kind, None


def _stage_view(st, cfg) -> dict:
    d = _stage_dict(st)
    kind, desc = _derived_kind(st, cfg)
    d["stored_kind"] = st.kind
    d["kind"] = kind
    d["label"] = workflow_mod.lane_label(st.id, Workflow([st]))
    d["description"] = desc or (workflow_mod.LANES[st.id][1] if st.id in workflow_mod.LANES else "")
    if kind != "agent":
        for k in _AGENT_ONLY:
            d.pop(k, None)
    if st.id == workflow_mod.END:
        for k in ("on_pass", "on_fail", "max_loops"):
            d.pop(k, None)
    return d


def workflow_view(name: str) -> dict:
    """The project's workflow as stages, the roles to choose from and how many tickets sit in each stage."""
    cfg = load_project(name)
    present, raw = _workflow_state(name)
    wf = workflow_mod.parse_workflow(raw if present else None)
    counts: dict[str, int] = {}
    for t in Board.for_config(cfg).tickets():
        counts[t.status] = counts.get(t.status, 0) + 1
    source = "default" if not present else ("preset" if isinstance(raw, str) else "custom")
    return {"project": name, "source": source, "preset": raw if isinstance(raw, str) else None,
            "stages": [_stage_view(s, cfg) for s in wf.stages], "counts": counts,
            "side_lanes": [{"id": i, "label": workflow_mod.LANES[i][0], "description": workflow_mod.LANES[i][1],
                            "count": counts.get(i, 0)} for i in ("needs_human", "paused")],
            "legend": LEGEND, "release": _release_block(cfg, name),
            "errors": workflow_mod.validate(wf), "presets": list(workflow_mod.PRESETS),
            "preset_stages": {n: [_stage_dict(s) for s in workflow_mod.preset(n).stages] for n in workflow_mod.PRESETS},
            "kinds": list(workflow_mod.KINDS), "models": list(workflow_mod.MODELS),
            "tools": executors.project_names(),  # stage tool dropdown; "" = the project's tool
            "roles": [n for n, _ in prompts.list_roles(paths.project_roles_dir(name))
                      if n not in prompts.STANDALONE_ROLES]}


def _release_block(cfg, name: str) -> dict:
    g = cfg.git
    enabled = bool(g.work_branch and g.work_branch != g.release_branch)
    try:
        info = release_info(cfg, Store(cfg.db_path), Board.for_config(cfg))
        unreleased = [u["id"] for u in info["unreleased"]]
    except Exception:
        unreleased = []
    mins = cfg.limits.remote_sync_minutes
    return {"enabled": enabled, "work_branch": g.work_branch, "release_branch": g.release_branch,
            "unreleased": unreleased, "next_check": f"every {mins} min while koi runs"}


def save_workflow(name: str, body: dict) -> dict:
    """POST/PUT {stages: [...]} or {preset: NAME}, optional move_to (a surviving stage for tickets of removed stages).

    400 {error, errors: [...]} (nothing written) for an invalid workflow, an unknown role, or removed stages that
    hold tickets without a valid move_to."""
    load_project(name)
    present, old_raw = _workflow_state(name)
    try:
        old_wf = workflow_mod.parse_workflow(old_raw if present else None)
        if isinstance(body.get("preset"), str):
            raw_new = body["preset"]
            wf_new = workflow_mod.preset(raw_new)
        elif isinstance(body.get("stages"), list):
            raw_new = [{k: v for k, v in st.items() if v is not None} if isinstance(st, dict) else st
                       for st in body["stages"]]
            for st in raw_new:  # the derived kind (auto_merge) is display only: keep what is stored
                if isinstance(st, dict):  # derived display fields are never stored
                    st.pop("label", None), st.pop("description", None)
                    sk = st.pop("stored_kind", None)
                    if st.get("id") == "ready_to_merge":
                        old_st = next((s for s in old_wf.stages if s.id == "ready_to_merge"), None)
                        if old_st is not None:
                            sk = old_st.kind  # always the stored kind, even if the client did not echo it
                        if sk:
                            st["kind"] = sk
            wf_new = workflow_mod.parse_workflow(raw_new)
        else:
            raise ValueError("send {stages: [...]} or {preset: NAME}")
    except (ValueError, TypeError) as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e), [str(e)])
    errors = workflow_mod.validate(wf_new)
    known = {n for n, _ in prompts.list_roles(paths.project_roles_dir(name))}
    for st in wf_new.stages:
        for r in st.roles:
            if r not in known:
                errors.append(f"stage {st.id}: unknown role {r!r}")
    if errors:
        raise ApiError(HTTPStatus.BAD_REQUEST, errors[0] if len(errors) == 1 else f"{len(errors)} problems in the workflow", errors)
    move_to = body.get("move_to")
    if move_to is not None and not isinstance(move_to, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "move_to must be a stage id")
    text = settings_mod.block_text("project", name, "workflow", raw_new)
    target = settings_mod.file_for("project", name)
    if text == (target.read_text() if target.exists() else ""):
        return {"ok": True, "changed": False, "moved": [], "workflow": workflow_view(name)}
    try:
        settings_mod.check_text("project", name, text)
        removed, moving = ops.workflow_removal(name, old_wf, wf_new, move_to)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e), [str(e)])
    moved = ops.workflow_move(name, wf_new, removed, moving, move_to) if moving else []
    settings_mod.write_file("project", name, text)
    return {"ok": True, "changed": True, "moved": moved, "workflow": workflow_view(name)}


def _role_name(name: str) -> str:
    try:
        return prompts.check_role_name(name)
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))


def _role_file(project: str, role: str):
    load_project(project)
    return paths.project_roles_dir(project) / f"{_role_name(role)}.md"


def roles_view(project: str) -> dict:
    load_project(project)
    return {"project": project, "roles": [{"name": n, "kind": k} for n, k in
                                         prompts.list_roles(paths.project_roles_dir(project))]}


def role_view(project: str, role: str) -> dict:
    f = _role_file(project, role)
    kind = prompts.role_kind(role, paths.project_roles_dir(project))
    if kind is None:
        raise ApiError(HTTPStatus.NOT_FOUND, f"no role {role!r}")
    builtin = prompts.builtin_text(role)
    return {"name": role, "kind": kind, "text": f.read_text() if f.is_file() else builtin,
            "has_builtin": builtin is not None, "differs": kind == "override" and f.read_text() != builtin}


def save_role(project: str, role: str, body: dict) -> dict:
    f = _role_file(project, role)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ApiError(HTTPStatus.BAD_REQUEST, "text must be a non-empty string")
    if len(text) > 200_000:
        raise ApiError(HTTPStatus.BAD_REQUEST, "text is too long")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text if text.endswith("\n") else text + "\n")
    return {"ok": True, "role": role_view(project, role), "roles": roles_view(project)["roles"]}


def reset_role(project: str, role: str) -> dict:
    """Delete the project's file: the built-in is used again (a custom role disappears)."""
    f = _role_file(project, role)
    if not f.is_file() and prompts.builtin_text(role) is None:
        raise ApiError(HTTPStatus.NOT_FOUND, f"no role {role!r}")
    custom = prompts.builtin_text(role) is None
    f.unlink(missing_ok=True)
    return {"ok": True, "deleted": custom, "role": None if custom else role_view(project, role),
            "roles": roles_view(project)["roles"]}


def role_diff(project: str, role: str) -> dict:
    """Unified diff of the built-in (nothing, for a custom role) against the project's file."""
    f = _role_file(project, role)
    builtin = prompts.builtin_text(role)
    if not f.is_file():
        if builtin is None:
            raise ApiError(HTTPStatus.NOT_FOUND, f"no role {role!r}")
        return {"name": role, "diff": "", "same": True}
    text = "".join(difflib.unified_diff((builtin or "").splitlines(keepends=True), f.read_text().splitlines(keepends=True),
                                        fromfile=f"built-in/{role}.md", tofile=f"project/{role}.md"))
    return {"name": role, "diff": text, "same": not text}


# --------------------------------------------------------------------- HTTP
GETS = [
    (re.compile(r"/api/actions"), lambda m: actions_view()),
    (re.compile(r"/api/sweeps"), lambda m: sweeps_view()),
    (re.compile(r"/api/projects/([^/]+)/workflow"), lambda m: workflow_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/roles"), lambda m: roles_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/roles/([^/]+)/diff"), lambda m: role_diff(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/roles/([^/]+)"), lambda m: role_view(m.group(1), unquote(m.group(2)))),
    (re.compile(r"/api/skills"), lambda m: skills_view(None)),
    (re.compile(r"/api/projects/([^/]+)/skills"), lambda m: skills_view(m.group(1))),
    (re.compile(r"/api/settings"), lambda m: settings_view(None)),
    (re.compile(r"/api/projects/([^/]+)/settings"), lambda m: settings_view(m.group(1))),
    (re.compile(r"/api/overview"), lambda m: overview()),
    (re.compile(r"/api/lan"), lambda m: lan_mod.lan_status(config_mod.load_global())),
    (re.compile(r"/api/devices"), lambda m: {"devices": devices.list_devices()}),
    (re.compile(r"/api/projects/([^/]+)/jobs"), lambda m: jobs_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/models"), lambda m: models_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/overhead"), lambda m: overhead_view(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)"), lambda m: project_detail(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/tickets/([^/]+)"), lambda m: ticket_detail(m.group(1), m.group(2))),
    (re.compile(r"/api/projects/([^/]+)/history"), lambda m: history(m.group(1))),
    (re.compile(r"/api/projects/([^/]+)/commits/([^/]+)"), lambda m: commit_detail(m.group(1), m.group(2))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/transcript"), lambda m: transcript(m.group(1), int(m.group(2)))),
    (re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots"), lambda m: shots(m.group(1), int(m.group(2)))),
]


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


SHOT_FILE = re.compile(r"/api/projects/([^/]+)/runs/(\d+)/shots/([^/]+)")


COOKIE = "koi_device"
class LanConfig:
    """Settings of the LAN listener: exact allowed Host values, cookie lifetime, `secure` cookie flag."""

    def __init__(self, port: int, hosts, host: str = "0.0.0.0", ttl_days: float = 30, secure: bool = False,
                 limiter: "devices.RateLimiter | None" = None):
        self.port, self.host, self.ttl_days, self.secure = port, host, ttl_days, secure
        self.hosts = {h.strip().lower() for h in hosts if h and h.strip()}
        self.limiter = limiter or devices.RateLimiter()

    @classmethod
    def from_env(cls) -> "LanConfig | None":
        raw = os.environ.get("KOI_LAN_PORT", "").strip()
        if not raw.isdigit() or int(raw) == 0:
            return None
        days = os.environ.get("KOI_DEVICE_DAYS", "").strip()
        return cls(int(raw), os.environ.get("KOI_LAN_HOSTS", "").split(","),
                   ttl_days=int(days) if days.isdigit() and int(days) > 0 else 30)


def make_handler(token: str, lan: "LanConfig | None" = None):
    # Two listeners share this handler. The LOCAL port (7777, published on 127.0.0.1 only) needs no login but
    # insists on a localhost Host header. The LAN port (7778, published on LAN addresses only) ALWAYS needs a
    # device cookie: Docker hides peer IPs and a LAN attacker can forge `Host: localhost`, so neither can
    # be trusted to tell "local" from "LAN". Which port took the request is the only trustworthy signal.
    class Handler(BaseHTTPRequestHandler):
        server_version = f"koi/{__version__}"

        def log_message(self, fmt, *args):  # quiet: only errors
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if self._cookie:
                self.send_header("Set-Cookie", self._cookie)
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline';"
                             " img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def _local_host(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ALLOWED_HOSTS

        def _device(self):
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie") or "")
            except Exception:
                return None
            return devices.check(c[COOKIE].value) if COOKIE in c else None

        def _lan_host(self) -> bool:
            return (self.headers.get("Host") or "").strip().lower() in lan.hosts

        def _pair(self):
            ip = self.client_address[0]
            if lan.limiter.locked(ip):
                return self._json(429, {"error": "too many attempts, try again later"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 4096)) or b"{}") if length else {}
                code = body.get("code") if isinstance(body, dict) else None
                label = body.get("label", "") if isinstance(body, dict) else ""
            except (ValueError, TypeError):
                code = label = None
            res = devices.redeem(code, str(label or ""), ttl_days=lan.ttl_days) if isinstance(code, str) else None
            if res is None:
                lan.limiter.fail(ip)
                return self._json(403, {"error": "invalid or expired code"})
            _id, tok = res
            attrs = f"{COOKIE}={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={int(lan.ttl_days * 86400)}"
            if lan.secure:
                attrs += "; Secure"
            self._cookie = attrs
            self._json(200, {"ok": True})

        _cookie = None

        def _gate(self, method: str, path: str) -> bool:
            """True when the request was answered here (host/login rules); False to carry on."""
            if lan is None or not getattr(self.server, "koi_lan", False):
                if not self._local_host():
                    self._json(403, {"error": "open the dashboard via http://localhost"})
                    return True
                return False
            if not self._lan_host():
                self._json(403, {"error": "unknown host"})
                return True
            if method == "GET" and path == "/pair":
                self._send(200, (STATIC / "pair.html").read_bytes(), "text/html; charset=utf-8")
                return True
            if method == "GET" and path == "/koi.css":  # static styles, no data: the pair page needs them before pairing
                self._send(200, assets.css_bundle(), "text/css; charset=utf-8")
                return True
            if method == "POST" and path == "/api/pair":
                self._pair()
                return True
            if self._device() is None:
                if method == "GET" and path in ("/", "/index.html"):
                    self.send_response(302)
                    self.send_header("Location", "/pair")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self._json(401, {"error": "pair this device first"})
                return True
            if path.startswith("/api/devices"):  # managing devices is local-only
                self._json(403, {"error": "device management is only available on the local port"})
                return True
            return False

        def do_GET(self):
            path = urlparse(self.path).path
            if self._gate("GET", path):
                return
            try:
                if path in ("/", "/index.html"):
                    html = (STATIC / "index.html").read_text().replace("__KOI_TOKEN__", token)
                    return self._send(200, html.encode(), "text/html; charset=utf-8")
                if path == "/favicon.svg":
                    return self._send(200, (STATIC / "favicon.svg").read_bytes(), "image/svg+xml")
                if path == "/koi.css":  # design system stylesheet (after the pairing gate, so LAN devices need a cookie too)
                    return self._send(200, assets.css_bundle(), "text/css; charset=utf-8")
                if path == "/qr.js":  # client-side QR encoder for the Phone access card (no external requests)
                    return self._send(200, (STATIC / "qr.js").read_bytes(), "text/javascript; charset=utf-8")
                if path == "/app.js":  # the page script bundle (static/js/*), after the pairing gate like /qr.js
                    return self._send(200, assets.js_bundle(), "text/javascript; charset=utf-8")
                m = SHOT_FILE.fullmatch(path)
                if m:
                    body, ctype = shot_file(m.group(1), int(m.group(2)), unquote(m.group(3)))
                    return self._send(200, body, ctype)
                if path == "/api/decisions":
                    q = parse_qs(urlparse(self.path).query)
                    try:
                        lim = int((q.get("limit") or ["30"])[0])
                    except ValueError:
                        lim = 30
                    return self._json(200, decisions_view((q.get("project") or [None])[0], (q.get("ticket") or [None])[0], lim))
                if path == "/api/queue":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, queue_view((q.get("project") or [None])[0]))
                if path == "/api/mcp":
                    q = parse_qs(urlparse(self.path).query)
                    return self._json(200, mcp_view((q.get("project") or [None])[0]))
                for pattern, fn in GETS:
                    m = pattern.fullmatch(path)
                    if m:
                        return self._json(200, fn(m))
                self._json(404, {"error": "not found"})
            except ApiError as e:
                self._json(e.status, {"error": str(e)})
            except Exception as e:
                print(f"[koi dash] GET {path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": f"internal error: {type(e).__name__}: {e}"[:300]})

        def do_POST(self):
            path = urlparse(self.path).path
            if self._gate("POST", path):
                return
            try:
                if not hmac.compare_digest(self.headers.get("X-Koi-Token", ""), token):
                    raise ApiError(HTTPStatus.FORBIDDEN, "missing or wrong token")
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY:
                    raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too large")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "invalid JSON")
                if not isinstance(body, dict):
                    raise ApiError(HTTPStatus.BAD_REQUEST, "expected a JSON object")
                q = parse_qs(urlparse(self.path).query)
                if "project" in q and "project" not in body:
                    body["project"] = q["project"][0]
                self._json(200, device_action(path) if path.startswith("/api/devices/")
                           else post_action(path, body, self.command))
            except ApiError as e:
                self._json(e.status, {"error": str(e), **({"errors": e.errors} if e.errors else {})})
            except SettingsError as e:
                self._json(400, {"error": "some settings were not saved", "errors": e.errors})
            except (ValueError, KeyError) as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                print(f"[koi dash] POST {path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._json(500, {"error": f"internal error: {type(e).__name__}: {e}"[:300]})

    Handler.do_DELETE = Handler.do_POST
    Handler.do_PUT = Handler.do_POST  # same token check and routes: PUT /api/projects/<n>/workflow, .../roles/NAME
    return Handler


def make_server(host: str = "127.0.0.1", port: int = 7777, token: str | None = None,
                lan: "LanConfig | None" = None) -> ThreadingHTTPServer:
    """The local server; with `lan`, `server.lan_server` is a second (not yet started) server on the LAN port."""
    token = token or secrets.token_urlsafe(24)
    handler = make_handler(token, lan)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.koi_token = token  # type: ignore[attr-defined]
    server.lan_server = None  # type: ignore[attr-defined]
    if lan is not None:
        try:
            ls = ThreadingHTTPServer((lan.host, lan.port), handler)
        except OSError:
            server.server_close()
            raise
        ls.daemon_threads = True
        ls.koi_lan = True  # type: ignore[attr-defined]
        server.lan_server = ls  # type: ignore[attr-defined]
    return server


def serve(host: str = "127.0.0.1", port: int = 7777) -> None:
    lan = LanConfig.from_env()
    server = make_server(host, port, lan=lan)
    if server.lan_server is not None:
        threading.Thread(target=server.lan_server.serve_forever, daemon=True).start()
        print(f"koi dashboard LAN listener on port {lan.port} (device login)", flush=True)
    print(f"koi dashboard on http://{'localhost' if host in ('0.0.0.0', '127.0.0.1') else host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
