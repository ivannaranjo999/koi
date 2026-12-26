"""Settings in their files: read, check, change and resolve them, for `koi config` and the dashboard. Importable
(no CLI or web code). The one module callers import: it re-exports the rest of the settings code.

    settings_schema.py    what a `Setting` is: scopes, types, groups, labels, RESET
    settings_sections.py  the tables of settings, the single source of truth (add a setting here)
    settings_registry.py  REGISTRY, built from the tables; all_settings, find
    settings_values.py    parse and validate values, which scope a key may live in
    settings_text.py      values, the docs table and the help as text

Scopes and files (all under KOI_HOME, see paths.py):
    global          config/koi.yaml                 machine-wide keys, e.g. `max_agents_total`, `kai.model`
    project         config/projects/<n>.yaml        dotted keys, e.g. `billing.max_parallel`
    global_default  config/koi.yaml, under `defaults:`  any project key except PROJECT_ONLY: the machine-wide
                    default every project inherits (a project's own value wins)
    secret_shared   config/secrets.env              UPPER_CASE names from config.SECRET_NAMES
    secret_project  config/projects/<n>.env         the same names, for one project (overrides the shared file)

Defaults are read from the dataclasses in config.py, never repeated in the tables. Secret values are never returned
and never appear in error messages.

A running koi re-reads a project's file when it changes (Engine.reload_config), so project settings apply
live (`restart=False`). Machine-wide settings, secrets, `project.repo` and `runner.kind` are fixed at start
(`restart=True`): a change applies the next time koi starts, except LIVE_GLOBAL, which jobs read when they run.

`python3 -m koi.settings --markdown` prints the settings table that docs/settings.md embeds.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

from koi import config as config_mod, paths, settings_aliases, settings_models, yamledit
from koi.settings_registry import REGISTRY, _build_registry, _live, all_settings, find  # noqa: F401  (re-exported)
from koi.settings_schema import (  # noqa: F401  (re-exported)
    APPLIES_TO, GROUPS, LABELS, NOT_SETTINGS, RESET, SCOPES, SECRET_SCOPES, TYPES, Setting, _default, _Reset, label_for,
)
from koi.settings_sections import (  # noqa: F401  (re-exported)
    _GLOBAL, _ROLE_FIELDS, _SECRETS, _SECTIONS, OWNER_ONLY, PROJECT_ONLY, RESTART_KEYS,
)
from koi.settings_text import _allowed, _default_cell, _where, epilog, markdown, show  # noqa: F401  (re-exported)
from koi.settings_values import (  # noqa: F401  (re-exported)
    _FALSE, _TRUE, _check_scope, _expect, _split_list, _what, machine_wide_ok, parse, validate,
)


def _path_for(setting: Setting, scope: str) -> list[str]:
    """Where the key lives inside the YAML file of `scope`."""
    return ["defaults", *setting.path] if scope == "global_default" else setting.path


def file_for(scope: str, name: str | None = None) -> Path:
    """The file a scope lives in. Project scopes need the project name."""
    if scope in ("global", "global_default"):
        return paths.global_config()
    if scope == "secret_shared":
        return paths.secrets_env()
    if not name:
        raise ValueError(f"{scope} settings need a project (pass -p NAME)")
    if scope == "project":
        return paths.project_config(name)
    if scope == "secret_project":
        return paths.project_env(name)
    raise ValueError(f"unknown scope {scope!r}")


def _read(scope: str, name: str | None) -> str:
    path = file_for(scope, name)
    if path.exists():
        return path.read_text()
    if scope == "project":
        raise ValueError(f"no project named {name!r} (run `koi init`)")
    return ""


def _lookup(data: Any, path: list[str]) -> tuple[bool, Any]:
    for p in path:
        if not isinstance(data, dict) or p not in data:
            return False, None
        data = data[p]
    return True, data


def _lookup_named(data: Any, path: list[str]) -> tuple[bool, Any]:
    """_lookup, falling back to the key's old names in the same file."""
    for p in (path, *settings_aliases.old_paths(path)):
        present, value = _lookup(data, p)
        if present:
            return True, value
    return False, None


def _default_for(s: Setting, scope: str, name: str | None) -> Any:
    """The built-in default; that of `models.routing.*` depends on the `models.quality_bias` in force."""
    if not s.key.startswith("models.routing."):
        return s.default
    bias = get("project", name, "models.quality_bias") if scope == "project" else {"set": False}
    if not bias["set"]:
        bias = get("global_default", None, "models.quality_bias")
    return settings_models.default_of(s, bias["value"])


def get(scope: str, name: str | None, key: str) -> dict:
    """{key, value, default, is_default, set, restart}. For secrets only {key, secret, set, is_default}: the
    value is never returned. `set` means the key is in the file; `value` falls back to the default."""
    s = find(key)
    _check_scope(s, scope)
    text = _read(scope, name)
    if s.secret:
        present = s.key in config_mod.parse_dotenv(text)
        return {"key": s.key, "secret": True, "set": present, "is_default": not present, "restart": s.restart}
    try:
        data = yaml.safe_load(text) if text else None
    except yaml.YAMLError as e:
        raise ValueError(f"{file_for(scope, name)} is not valid YAML: {e}") from None
    present, value = _lookup_named(data, _path_for(s, scope))
    default = _default_for(s, scope, name)
    if not present:
        value = default
    return {"key": s.key, "value": value, "default": default, "is_default": value == default,
            "set": present, "restart": s.restart or scope == "global_default"}


def check_text(scope: str, name: str | None, text: str) -> None:
    """Raise ValueError when `text` would not load as this scope's file (checked on a temp copy)."""
    if scope in SECRET_SCOPES:
        config_mod.parse_dotenv(text)
        return
    with tempfile.TemporaryDirectory(prefix="koi-config-") as d:
        tmp = Path(d) / ("koi.yaml" if scope in ("global", "global_default") else f"{name}.yaml")
        tmp.write_text(text)
        try:
            if scope in ("global", "global_default"):
                config_mod.load_global(tmp)
            else:
                config_mod.load(tmp, with_secrets=False)
        except Exception as e:  # any loader failure means koi would not start with this file
            detail = f"missing key {e}" if isinstance(e, KeyError) else str(e)
            raise ValueError(f"the change would break the config: {detail}") from None


def write_file(scope: str, name: str | None, text: str) -> Path:
    """Back up the current file and replace it atomically (.env files: mode 600)."""
    path = file_for(scope, name)
    yamledit.backup(path)
    yamledit.atomic_write(path, text, mode=0o600 if scope in SECRET_SCOPES else None)
    return path


def apply_changes(scope: str, name: str | None, changes: dict[str, Any]) -> Path | None:
    """Validate every change first, then write the file once. A value of RESET goes back to the default.
    Returns the file written, or None when nothing changed. Raises ValueError and writes nothing on error."""
    plan: list[tuple[Setting, Any]] = []
    errors: list[str] = []
    for key, raw in changes.items():
        try:
            s = find(key)
            _check_scope(s, scope)
            plan.append((s, RESET if raw is RESET else validate(s, parse(s, raw))))
        except ValueError as e:
            errors.append(str(e))
    if errors:
        raise ValueError("\n".join(errors))
    old = _read(scope, name)
    new = old
    for s, value in plan:
        if scope in SECRET_SCOPES:
            new = yamledit.env_unset(new, s.key) if value is RESET else yamledit.env_set(new, s.key, value)
        elif value is RESET:
            new = yamledit.delete_key(new, _path_for(s, scope))
            if scope == "global_default" or settings_aliases.old_names(s.key):
                new = _prune_empty(new, _path_for(s, scope)[:-1])
        else:
            new = yamledit.set_value(new, _path_for(s, scope), value)
        if scope not in SECRET_SCOPES:
            new = settings_aliases.drop_old(new, _path_for(s, scope), yamledit.delete_key, _prune_empty)
    if new != old and scope in ("global", "global_default"):
        new = _migrate_legacy(new)
    if new == old:
        if scope in SECRET_SCOPES and file_for(scope, name).exists():
            file_for(scope, name).chmod(0o600)
        return None
    check_text(scope, name, new)
    return write_file(scope, name, new)


def _prune_empty(text: str, path: list[str]) -> str:
    """Remove `path` and its parents while they are empty, so no `defaults:` (null) is left in the file."""
    while path:
        ok, value = _lookup(yaml.safe_load(text) if text.strip() else None, path)
        if not ok or value not in (None, {}):
            break
        text = yamledit.delete_key(text, path)
        path = path[:-1]
    return text


def _migrate_legacy(text: str) -> str:
    """A top-level `max_parallel` in koi.yaml becomes `defaults.billing.max_parallel` (only if that is unset)."""
    data = yaml.safe_load(text) if text.strip() else None
    if not isinstance(data, dict) or "max_parallel" not in data:
        return text
    old = data["max_parallel"]
    if isinstance(old, int) and not isinstance(old, bool) and old >= 1 and not _lookup(data, ["defaults", "billing", "max_parallel"])[0]:
        text = yamledit.set_value(text, ["defaults", "billing", "max_parallel"], old)
    return yamledit.delete_key(text, ["max_parallel"])


def set_value(scope: str, name: str | None, key: str, value: Any) -> Path | None:
    return apply_changes(scope, name, {key: value})


def reset_to_default(scope: str, name: str | None, key: str) -> Path | None:
    """Remove the key from its file (a .env key becomes an empty `KEY=` placeholder)."""
    return apply_changes(scope, name, {key: RESET})


def resolve(name: str | None, key: str) -> dict:
    """Where a key's effective value comes from for project `name`:
    {key, value, origin, project_value, machine_value, default, set_in_project, set_in_machine}.
    origin is "project", "machine-wide" or "built-in default" (secrets: "not set" instead of the default,
    and no values at all). A global setting (no project) only has the machine level."""
    s = find(key)
    if s.secret:
        project_set = bool(name) and s.key in config_mod.parse_dotenv(_read("secret_project", name))
        machine_set = s.scope == "secret_shared" and s.key in config_mod.parse_dotenv(_read("secret_shared", None))
        origin = "project" if project_set else "machine-wide" if machine_set else "not set"
        return {"key": s.key, "secret": True, "origin": origin, "set": project_set or machine_set,
                "set_in_project": project_set, "set_in_machine": machine_set}
    if s.scope == "global":
        g = get("global", None, key)
        return {"key": s.key, "value": g["value"], "origin": "machine-wide" if g["set"] else "built-in default",
                "project_value": None, "machine_value": g["value"] if g["set"] else None, "default": s.default,
                "set_in_project": False, "set_in_machine": g["set"]}
    mach = get("global_default", None, key) if machine_wide_ok(s) else None
    proj = get("project", name, key)
    in_machine = bool(mach and mach["set"])
    origin = "project" if proj["set"] else "machine-wide" if in_machine else "built-in default"
    value = proj["value"] if proj["set"] else mach["value"] if in_machine else proj["default"]
    return {"key": s.key, "value": value, "origin": origin,
            "project_value": proj["value"] if proj["set"] else None,
            "machine_value": mach["value"] if in_machine else None, "default": proj["default"],
            "set_in_project": proj["set"], "set_in_machine": in_machine}


def overrides(key: str) -> list[str]:
    """Projects whose own file sets `key` (so a machine-wide change does not reach them)."""
    s = find(key)
    out = []
    for name in config_mod.projects():
        try:
            if s.secret:
                hit = s.key in config_mod.parse_dotenv(_read("secret_project", name))
            else:
                hit = get("project", name, key)["set"]
        except ValueError:
            continue  # an unreadable project file overrides nothing we can tell
        if hit:
            out.append(name)
    return out


def read_path(scope: str, name: str | None, path: list[str]) -> tuple[bool, Any]:
    """(present, value) of a YAML key that has no Setting of its own, e.g. `workflow`. Not for secrets."""
    text = _read(scope, name)
    try:
        data = yaml.safe_load(text) if text else None
    except yaml.YAMLError as e:
        raise ValueError(f"{file_for(scope, name)} is not valid YAML: {e}") from None
    return _lookup_named(data, path)


class _IndentedDumper(yaml.SafeDumper):
    """Lists indented under their key (`workflow:` then `  - id: x`), which koi's line-by-line YAML editor can re-read."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def block_text(scope: str, name: str | None, key: str, value: Any, text: str | None = None) -> str:
    """The file's text with the top-level `key` set to `value`. Nothing is written. A string stays one line;
    anything else (a list of stage mappings) is written as a YAML block, so comments inside the old block go."""
    old = _read(scope, name) if text is None else text
    new = yamledit.delete_key(old, [key])  # unchanged when the key is absent
    if isinstance(value, str) or value is None:
        new = yamledit.set_value(new, [key], value)
    else:
        if new and not new.endswith("\n"):
            new += "\n"
        new += yaml.dump({key: value}, Dumper=_IndentedDumper, default_flow_style=False, sort_keys=False, allow_unicode=True)
    if yaml.safe_load(new).get(key) != value:  # the editor's own check, repeated for block values
        raise ValueError(f"could not write {key} to {file_for(scope, name)}")
    return new


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["--markdown"]:
        print("usage: python3 -m koi.settings --markdown", file=sys.stderr)
        return 2
    sys.stdout.write(markdown())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
