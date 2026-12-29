"""`koi mcp`: manage the MCP server registry from the terminal.

Servers live in `mcp.servers` of the project file (`-p NAME`) or, without -p, under `defaults:` in config/koi.yaml
(machine-wide). Edits go through koi.yamledit so comments survive. Secret VALUES go only to `secrets.env`
(machine-wide) or `projects/<n>.env`, mode 600; they are asked with a hidden prompt (or `--secret-from-env`)
and never printed or put in yaml. Assigning a `writes_outside_repo` server to a stage needs human approval.
"""
from __future__ import annotations

import copy
import getpass
import os
import sys
from typing import Any

from koi import (
    config as config_mod, mcp as mcp_mod, mcp_health_cli, mcp_usage_cli, prompt, settings, workflow as w,
    yamledit, filewrite, envedit, config_secrets,
)
from koi.kai import inside

ACTIONS = ("list", "add", "edit", "remove", "enable", "disable", "assign", "import", "test", "status", "usage")


def _fail(msg: str) -> "SystemExit":
    print(f"koi: {msg}", file=sys.stderr)
    return SystemExit(1)


def _scope(args) -> tuple[str, str | None]:
    """("project", NAME) with -p, else ("global_default", None) = machine-wide."""
    name = getattr(args, "project", None)
    if name:
        if not config_mod.exists(name):
            raise _fail(f"no project named {name!r} (run `koi init`)")
        return "project", name
    return "global_default", None


def _path(scope: str) -> list[str]:
    return ["defaults", "mcp", "servers"] if scope == "global_default" else ["mcp", "servers"]


def _own(scope: str, pname: str | None) -> dict:
    """The server mapping written at this level (raw)."""
    ok, v = settings.read_path(scope, pname, _path(scope))
    return dict(v) if ok and isinstance(v, dict) else {}


def _effective(pname: str | None) -> dict:
    """Machine-wide servers with the project's entries merged on top (as the loader does)."""
    merged = copy.deepcopy(_own("global_default", None))
    if pname:
        merged = config_mod.deep_merge(merged, _own("project", pname))
    return merged


def _leaves(path: list[str], value: Any):
    """(path, scalar-or-list) pairs: yamledit writes scalars and flat lists, so mappings are written key by key."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _leaves([*path, str(k)], v)
    else:
        yield path, value


def _write(scope: str, pname: str | None, path: list[str], value: Any = None, delete: bool = False,
           drop: tuple[str, ...] = ()) -> None:
    """Set (mapping values key by key) or delete one key in the scope's file (comments kept; `drop` = child keys
    to delete), check the whole file loads, then write it."""
    old = settings._read(scope, pname)
    new = old
    if delete:
        new = yamledit.delete_key(new, path)
        new = settings._prune_empty(new, path[:-1])
    else:
        for k in drop:
            new = yamledit.delete_key(new, [*path, k])
        for p, v in _leaves(path, value):
            new = yamledit.set_value(new, p, v)
    if new == old:
        return
    try:
        settings.check_text(scope, pname, new)
    except ValueError as e:
        raise _fail(str(e))
    from koi.commands import config_cmd

    config_cmd._changed(settings.write_file(scope, pname, new), None, scope)


def _secret_files(scope: str, pname: str | None) -> tuple[str, str | None]:
    return ("secret_project", pname) if scope == "project" else ("secret_shared", None)


def _secret_is_set(pname: str | None, var: str) -> bool:
    for sc, n in ([("secret_project", pname)] if pname else []) + [("secret_shared", None)]:
        p = settings.file_for(sc, n)
        if p.exists() and config_secrets.parse_dotenv(p.read_text()).get(var):
            return True
    return False


def _store_secrets(args, scope: str, pname: str | None, names: list[str]) -> None:
    """Ask for (or read from the environment) each secret value and write it to the env file. Never echoes."""
    if not names:
        return
    if inside.inside():
        print(f"note: values of {', '.join(names)} are hidden from kAI and were not saved here; put them in "
              f"{settings.file_for(*_secret_files(scope, pname))} on your computer", file=sys.stderr)
        return
    sc, n = _secret_files(scope, pname)
    mapping: dict[str, str] = {}
    for item in getattr(args, "secret_from_env", None) or []:
        if "=" in item:
            k, v = item.split("=", 1)
            mapping[k] = v
        elif len(names) == 1:
            mapping[names[0]] = item
        else:
            raise _fail("with several secrets use --secret-from-env NAME=VAR (NAME is the secret's variable name)")
    text = settings._read(sc, n)
    changed = False
    for var in names:
        value = None
        if var in mapping:
            value = os.environ.get(mapping[var])
            if not value:
                raise _fail(f"--secret-from-env: the environment variable {mapping[var]} is not set or empty")
        elif prompt.interactive(args):
            try:
                value = getpass.getpass(f"value of {var} (hidden, empty = leave as is): ")
            except (EOFError, KeyboardInterrupt):
                prompt._cancel()
            value = value or None
        if value is None:
            if not _secret_is_set(pname, var):
                print(f"note: {var} has no value yet; use --secret-from-env VAR or run in a terminal "
                      f"to be asked (it is shown as 'missing' in `koi mcp list`)", file=sys.stderr)
            continue
        try:
            text = envedit.env_set(text, var, value)
        except ValueError as e:
            raise _fail(f"{var}: {e}")
        changed = True
    if changed:
        filewrite.backup(settings.file_for(sc, n))
        filewrite.atomic_write(settings.file_for(sc, n), text, mode=0o600)
        print(f"saved secret value(s) to {settings.file_for(sc, n)} (mode 600; values are never shown)")


def _kv(items: list[str] | None, what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for it in items or []:
        if "=" not in it or it.startswith("="):
            raise _fail(f"{what} must look like NAME=VALUE (got {it!r})")
        k, v = it.split("=", 1)
        out[k.strip()] = v
    return out


def _need_name(args, action: str) -> str:
    names = list(args.names)
    if not names:
        if prompt.interactive(args):
            return prompt.ask("Server name")
        raise _fail(f"koi mcp {action}: missing NAME (the server's name; see `koi mcp list`)")
    if len(names) > 1:
        raise _fail(f"koi mcp {action} takes one NAME (got {len(names)})")
    return names[0]


def _definition_from_args(args, base: dict | None) -> dict:
    d = copy.deepcopy(base) if base else {}
    if args.transport:
        d["transport"] = args.transport
    if args.command:
        d["command"] = args.command
    if args.arg:
        d["args"] = list(args.arg)
    if args.url:
        d["url"] = args.url
    if args.env:
        d["env"] = {**d.get("env", {}), **_kv(args.env, "--env")}
    if args.header:
        d["headers"] = {**d.get("headers", {}), **_kv(args.header, "--header")}
    if args.secret_env:
        d["secret_env"] = list(dict.fromkeys([*d.get("secret_env", []), *args.secret_env]))
    if args.secret_header:
        sh = _kv(args.secret_header, "--secret-header")
        d["secret_headers"] = {**d.get("secret_headers", {}), **sh}
    if args.description is not None:
        d["description"] = args.description
    if args.writes_outside_repo is not None:
        d["writes_outside_repo"] = args.writes_outside_repo
        if not args.writes_outside_repo:
            d.pop("approved_stages", None)
    if "transport" not in d and d.get("url"):
        d["transport"] = "http"
    return d


def _secret_vars(d: dict) -> list[str]:
    return list(dict.fromkeys([*d.get("secret_env", []), *(d.get("secret_headers") or {}).values()]))


def _validated(name: str, d: dict) -> dict:
    try:
        mcp_mod.validate_server(name, d)
    except ValueError as e:
        raise _fail(str(e))
    return d


# ------------------------------------------------------------------ subcommands
def cmd_list(args) -> int:
    scope, pname = _scope(args)
    mine = {"machine-wide": _own("global_default", None)}
    if pname:
        mine["project"] = _own("project", pname)
    eff = _effective(pname)
    from koi import textfmt

    if not eff:
        return textfmt.empty("No MCP servers defined (add one with koi mcp add NAME ...).")
    stages: dict[str, list[str]] = {}
    if pname:
        wf, _ = _workflow(pname)
        for st in wf.stages:
            for u in mcp_mod.parse_uses(st.id, st.mcp) if st.mcp else []:
                stages.setdefault(u.server, []).append(st.id)
    rows = []
    for name in sorted(eff):
        origin = ", ".join(k for k, v in mine.items() if name in v) or "-"
        try:
            s = mcp_mod.validate_server(name, eff[name])
        except ValueError as e:
            rows.append((name, origin, "-", "invalid", "-", "-", textfmt.plain(str(e))))
            continue
        what = s.command + (" " + " ".join(s.args) if s.args else "") if s.transport == "stdio" else s.url
        secrets = [v for v in s.secret_env] + list(s.secret_headers.values())
        state = "enabled" if s.enabled else "disabled"
        if s.writes_outside_repo:
            state += ", writes outside repo"
        rows.append((name, origin, s.transport, state, ", ".join(stages.get(name, [])) or "-",
                     ", ".join(f"{v}: {inside.secret_state(_secret_is_set(pname, v), 'missing')}" for v in secrets) or "-",
                     what))
    print(textfmt.table(["NAME", "SCOPE", "TRANSPORT", "STATE", "STAGES", "SECRETS", "COMMAND"], rows, flex=6))
    return 0


def cmd_add(args) -> int:
    scope, pname = _scope(args)
    name = _need_name(args, "add")
    if name in _own(scope, pname):
        raise _fail(f"server {name!r} already exists here (use `koi mcp edit {name}`)")
    if prompt.interactive(args) and not (args.command or args.url):
        args.transport = args.transport or ["stdio", "http", "sse"][prompt.choose(
            "Transport?", ["stdio (a command)", "http (a url)", "sse (a url)"], default=0)]
        if args.transport == "stdio":
            args.command = prompt.ask("Command (e.g. npx)")
        else:
            args.url = prompt.ask("URL")
    if not (args.command or args.url):
        raise _fail(f"koi mcp add {name}: missing --command CMD (stdio) or --url URL (http/sse)")
    d = _validated(name, _definition_from_args(args, None))
    _write(scope, pname, [*_path(scope), name], d)
    _store_secrets(args, scope, pname, _secret_vars(d))
    mcp_health_cli.after_change(args, name, pname)
    return 0


def cmd_edit(args) -> int:
    scope, pname = _scope(args)
    name = _need_name(args, "edit")
    own = _own(scope, pname)
    if name not in own:
        raise _fail(f"no server {name!r} at this level (see `koi mcp list`" + ("" if pname else "; use -p NAME for a project's")
                    + ")")
    d = _definition_from_args(args, own[name])
    if d == own[name] and not args.secret_from_env:
        print("unchanged (nothing to change: pass --command, --url, --arg, --env, ... )")
        return 0
    _validated(name, d)
    _write(scope, pname, [*_path(scope), name], d, drop=tuple(k for k in own[name] if k not in d))
    _store_secrets(args, scope, pname, _secret_vars(d) if (args.secret_env or args.secret_header
                                                           or args.secret_from_env) else [])
    mcp_health_cli.after_change(args, name, pname)
    return 0


def _users(name: str, pname: str) -> list[str]:
    wf, _ = _workflow(pname)
    return [st.id for st in wf.stages if name in [u.server for u in mcp_mod.parse_uses(st.id, st.mcp)]]


def cmd_remove(args) -> int:
    scope, pname = _scope(args)
    name = _need_name(args, "remove")
    if name not in _own(scope, pname):
        raise _fail(f"no server {name!r} at this level (see `koi mcp list`)")
    projs = [pname] if pname else config_mod.projects()
    for p in projs:
        if pname is None and name in _own("project", p):
            continue  # the project defines its own entry; the machine-wide one is not what it uses
        used = _users(name, p)
        if used:
            raise _fail(f"{name} is assigned to stage(s) {', '.join(used)} of project {p}; unassign first "
                        f"(`koi mcp assign STAGE ... -p {p}` without {name})")
    _write(scope, pname, [*_path(scope), name], delete=True)
    print(f"removed {name}. Secret values in the .env files are left as they are.")
    return 0


def _set_enabled(args, on: bool) -> int:
    scope, pname = _scope(args)
    name = _need_name(args, "enable" if on else "disable")
    own = _own(scope, pname)
    if name not in own:
        if pname and name in _own("global_default", None):  # override only the flag for this project
            _write(scope, pname, [*_path(scope), name, "enabled"], on)
            return 0
        raise _fail(f"no server {name!r} (see `koi mcp list`)")
    _write(scope, pname, [*_path(scope), name, "enabled"], on)
    return 0


def cmd_enable(args) -> int:
    return _set_enabled(args, True)


def cmd_disable(args) -> int:
    return _set_enabled(args, False)


def _workflow(pname: str):
    present, raw = settings.read_path("project", pname, ["workflow"])
    return w.parse_workflow(raw if present else None), (raw if present else None)


from koi.mcp_assign_cli import cmd_assign
from koi.mcp_import_cli import cmd_import  # noqa: E402,F401


def run(args) -> int:
    if args.action is None:
        from koi import cli

        short = {"list": "ls", "remove": "rm"}
        cli._missing(getattr(args, "cmd", None) or "mcp", f"action (one of {', '.join(short.get(a, a) for a in ACTIONS)})")
    if args.action in ("list",) and args.names:
        raise _fail("koi mcp ls takes no arguments")
    if args.action in ("test", "status"):
        return getattr(mcp_health_cli, f"cmd_{args.action}")(args)
    if args.action == "usage":
        return mcp_usage_cli.cmd_usage(args)
    return globals()[f"cmd_{args.action}"](args)
