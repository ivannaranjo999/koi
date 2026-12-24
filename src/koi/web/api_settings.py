"""Dashboard settings and skills handlers (T-352, moved verbatim from server.py)."""

from __future__ import annotations

import re
from http import HTTPStatus
from koi import config as config_mod, places, prompts, paths, settings as settings_mod, settings_aliases, skills as skills_mod, yamledit
from typing import Any
from koi.web import common
from koi.web.common import ApiError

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
    common.load_project(project)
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
    cfg = common.load_project(name) if name else None
    items = []
    for s in _settings_for(project):
        row_scope = _scope_of(s, project)
        cur = settings_mod.get(row_scope, name, s.key)
        item = {"key": s.key, "label": s.label, "applies_to": s.applies_to, "type": s.type, "group": s.group, "help": s.help, "restart": s.restart,
                "secret": s.secret, "choices": list(s.choices), "min": s.min, "max": s.max,
                "nullable": s.nullable, "family": s.family, "place": places.place_of(s.key, s.group)}
        if s.secret:
            item["set"] = bool(cur["set"])
        else:
            item.update(default=cur["default"], value=cur["value"], is_default=cur["is_default"], set=cur["set"])
            if project is not None and s.scope == "project":
                r = settings_mod.resolve(name, s.key)
                value, origin = places.detected(cfg.repo, s.key, r["value"], r["origin"], cfg.git.verify_command)
                item.update(value=value, is_default=r["origin"] == "built-in default", origin=origin,
                            machine_value=r["machine_value"], set_in_project=r["set_in_project"],
                            set_in_machine=r["set_in_machine"], machine_wide_ok=settings_mod.machine_wide_ok(s))
            elif project is None:
                item["origin"] = "machine-wide" if cur["set"] else "built-in default"
                if row_scope == "global_default":
                    item["scope"] = "global_default"
                    item["overridden_by"] = settings_mod.overrides(s.key)
        if s.key in settings_mod.OWNER_ONLY:  # runs on the host: shown, never written here (save_settings refuses it)
            item.update(readonly=True, lines=settings_mod.OWNER_ONLY[s.key].lines(item["value"]))
        items.append(item)
    out = {"scope": scope, "project": name, "restart_command": RESTART_COMMAND,
           "groups": [{"id": g, "help": h} for g, h in settings_mod.GROUPS.items()], "settings": items,
           "places": [{"id": i, "title": title, "empty": places.EMPTY_NOTE.get(i)} for i, (title, _) in places.PLACES.items()]}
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
    reset = [settings_aliases.canonical(k) for k in reset]  # old setting names keep working; the new one wins
    changes = {settings_aliases.canonical(k): v
               for k, v in sorted(changes.items(), key=lambda kv: kv[0] not in settings_aliases.ALIASES)}
    known = {s.key: s for s in _settings_for(project)}
    refused = {k: m.REFUSAL for k, m in settings_mod.OWNER_ONLY.items() if k in reset or k in changes}
    if refused:
        raise SettingsError(refused)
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
    Writes only that key, comments kept, checked like the file loader: the same as `koi skill assign`."""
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
