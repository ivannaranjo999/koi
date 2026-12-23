"""Dashboard workflow, stage and role-prompt handlers (T-092; moved verbatim from server.py in T-352)."""

from __future__ import annotations

import difflib
from http import HTTPStatus
from koi.workflow import Workflow
from koi import executors, prompts, workflow as workflow_mod, ops, paths, settings as settings_mod
from koi.board import Board
from koi.store import Store
from koi.web import api_board, common
from koi.web.common import ApiError

# --------------------------------------------------------------------- workflow and roles (T-092)
STAGE_KEYS = ("id", "title", "kind", "roles", "model", "tools", "skills", "tool", "command", "max_turns", "on_pass", "on_fail", "max_loops",
              "when", "checklist")


def _stage_dict(st) -> dict:
    return {k: getattr(st, k) for k in STAGE_KEYS}


def _workflow_state(name: str) -> tuple[bool, object]:
    try:
        return settings_mod.read_path("project", name, ["workflow"])
    except ValueError as e:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(e))


LEGEND = {"agent": "an AI works on it", "automatic": "koi does it without AI", "human": "waits for you",
          "approve": "waits for your OK: you say OK, or answer what to change"}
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
    d["mcp"] = list(st.mcp)  # T-370: the stage cards show a health dot per server (and a save keeps the assignment)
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
    cfg = common.load_project(name)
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
            "kinds": list(workflow_mod.KINDS), "whens": list(workflow_mod.WHENS), "models": list(workflow_mod.MODELS),
            "tools": executors.project_names(),  # stage tool dropdown; "" = the project's tool
            "roles": [n for n, _ in prompts.list_roles(paths.project_roles_dir(name))
                      if n not in prompts.STANDALONE_ROLES]}


def _release_block(cfg, name: str) -> dict:
    g = cfg.git
    enabled = bool(g.work_branch and g.work_branch != g.release_branch)
    try:
        info = api_board.release_info(cfg, Store(cfg.db_path), Board.for_config(cfg))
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
    common.load_project(name)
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
    common.load_project(project)
    return paths.project_roles_dir(project) / f"{_role_name(role)}.md"


def roles_view(project: str) -> dict:
    common.load_project(project)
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
