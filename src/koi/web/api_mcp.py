"""Dashboard MCP server API (T-194; moved verbatim from server.py in T-352)."""

from __future__ import annotations

import re
from http import HTTPStatus
from urllib.parse import unquote
from koi import config as config_mod, settings as settings_mod, mcp as mcp_mod, mcp_cli, yamledit
from koi.web import common
from koi.web.common import ApiError

# --------------------------------------------------------------------- MCP servers (T-194)
_MCP_FIELDS = ("transport", "command", "args", "url", "env", "secret_env", "headers", "secret_headers", "description",
               "enabled", "writes_outside_repo")


def _mcp_scope(project) -> tuple[str, str | None]:
    if project in (None, ""):
        return "global_default", None
    if not isinstance(project, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, "project must be a project name")
    common.load_project(project)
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
    common.load_project(pname)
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
