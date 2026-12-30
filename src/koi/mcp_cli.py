"""`koi create mcp`, `koi set mcp` and `koi delete mcp`: change the MCP server registry from the terminal. `mcp_get` shows
it, `mcp_edit` opens one definition in the editor, `mcp_import_cli` copies servers from personal configs.

Servers live in `mcp.servers` of the project file (`-p NAME`) or, without -p, under `defaults:` in config/koi.yaml
(machine-wide). Edits go through koi.yamledit so comments survive. Secret VALUES go only to `secrets.env`
(machine-wide) or `projects/<n>.env`, mode 600; they are asked with a hidden prompt (or `--secret-from-env`)
and never printed or put in yaml. A stage gets its servers with `koi set workflow --stage ID mcp=A,B` (`commands/stage_set.py`).
"""
from __future__ import annotations

import copy
import getpass
import os
import sys
from typing import Any, Iterable

from koi import (
    cli, cli_scope, config as config_mod, mcp as mcp_mod, mcp_health_cli, prompt, settings, workflow as w,
    yamledit, filewrite, envedit, config_secrets,
)
from koi.commands import pairs
from koi.kai import inside

SET_KEYS = {"enabled": "true or false (false keeps the definition, but no run gets the server)"}  # koi set mcp NAME KEY=VALUE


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


def _gone(old: dict, new: dict) -> list[tuple[str, ...]]:
    """The keys of `old`, at any depth, that `new` no longer has."""
    out: list[tuple[str, ...]] = []
    for k, v in old.items():
        if k not in new:
            out.append((str(k),))
        elif isinstance(v, dict) and isinstance(new[k], dict):
            out += [(str(k), *rest) for rest in _gone(v, new[k])]
    return out


def save(scope: str, pname: str | None, path: list[str], value: Any = None, delete: bool = False,
         drop: Iterable[tuple[str, ...]] = ()) -> None:
    """Set (mapping values key by key) or delete one key in the scope's file (comments kept; `drop` = paths below it
    to delete), check the whole file loads, then write it. ValueError: nothing was written."""
    old = settings._read(scope, pname)
    new = old
    if delete:
        new = yamledit.delete_key(new, path)
        new = settings._prune_empty(new, path[:-1])
    else:
        for k in drop:
            new = yamledit.delete_key(new, [*path, *k])
        for p, v in _leaves(path, value):
            new = yamledit.set_value(new, p, v)
    if new == old:
        return
    settings.check_text(scope, pname, new)
    from koi.commands import config_cmd

    config_cmd._changed(settings.write_file(scope, pname, new), None, scope)


def _write(scope: str, pname: str | None, path: list[str], value: Any = None, **how) -> None:
    """`save` for a command: what is wrong ends it."""
    try:
        save(scope, pname, path, value, **how)
    except ValueError as e:
        raise cli_scope.fail(str(e))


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
            raise cli_scope.fail("with several secrets use --secret-from-env NAME=VAR (NAME is the secret's variable name)")
    text = settings._read(sc, n)
    changed = False
    for var in names:
        value = None
        if var in mapping:
            value = os.environ.get(mapping[var])
            if not value:
                raise cli_scope.fail(f"--secret-from-env: the environment variable {mapping[var]} is not set or empty")
        elif prompt.interactive(args):
            try:
                value = getpass.getpass(f"value of {var} (hidden, empty = leave as is): ")
            except (EOFError, KeyboardInterrupt):
                prompt._cancel()
            value = value or None
        if value is None:
            if not _secret_is_set(pname, var):
                print(f"note: {var} has no value yet; use --secret-from-env VAR or run in a terminal "
                      f"to be asked (it is shown as 'missing' in `koi get mcp`)", file=sys.stderr)
            continue
        try:
            text = envedit.env_set(text, var, value)
        except ValueError as e:
            raise cli_scope.fail(f"{var}: {e}")
        changed = True
    if changed:
        filewrite.backup(settings.file_for(sc, n))
        filewrite.atomic_write(settings.file_for(sc, n), text, mode=0o600)
        print(f"saved secret value(s) to {settings.file_for(sc, n)} (mode 600; values are never shown)")


def _kv(items: list[str] | None, what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for it in items or []:
        if "=" not in it or it.startswith("="):
            raise cli_scope.fail(f"{what} must look like NAME=VALUE (got {it!r})")
        k, v = it.split("=", 1)
        out[k.strip()] = v
    return out


def _need_name(args) -> str:
    if args.name:
        return args.name
    if prompt.interactive(args):
        return prompt.ask("Server name")
    raise cli_scope.fail(f"koi {args.cmd} mcp: missing NAME (the server's name; see `koi get mcp`)")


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
        raise cli_scope.fail(str(e))
    return d


def no_server(name: str, pname: str | None) -> SystemExit:
    return cli_scope.fail(f"no server {name!r} at this level (see `koi get mcp`" + ("" if pname else "; use -p NAME for a project's") + ")")


def merged(name: str, d: dict, pname: str | None) -> dict:
    """A definition as the loader reads it: a project's entry may change only a part of the machine-wide one."""
    return config_mod.deep_merge(_own("global_default", None).get(name) or {}, d) if pname else d


# ------------------------------------------------------------------ the verbs
def create_mcp(args) -> int:
    if args.do_import:
        from koi import mcp_import_cli  # it imports this module

        return mcp_import_cli.import_mcp(args)
    if args.from_file or args.store_secrets:
        cli._SUBS["create mcp"].error("--from and --store-secrets belong to --import")
    if len(args.names) > 1:
        raise cli_scope.fail(f"koi create mcp takes one NAME (got {len(args.names)})")
    args.name = next(iter(args.names), None)
    scope, pname = cli_scope.scope(args)
    name = _need_name(args)
    if name in _own(scope, pname):
        raise cli_scope.fail(f"server {name!r} already exists here (use `koi set mcp {name}`)")
    if prompt.interactive(args) and not (args.command or args.url):
        args.transport = args.transport or ["stdio", "http", "sse"][prompt.choose(
            "Transport?", ["stdio (a command)", "http (a url)", "sse (a url)"], default=0)]
        if args.transport == "stdio":
            args.command = prompt.ask("Command (e.g. npx)")
        else:
            args.url = prompt.ask("URL")
    if not (args.command or args.url):
        raise cli_scope.fail(f"koi create mcp {name}: missing --command CMD (stdio) or --url URL (http/sse)")
    d = _validated(name, _definition_from_args(args, None))
    _write(scope, pname, [*_path(scope), name], d)
    _store_secrets(args, scope, pname, _secret_vars(d))
    mcp_health_cli.after_change(args, name, pname)
    return 0


def set_mcp(args) -> int:
    scope, pname = cli_scope.scope(args)
    name = _need_name(args)
    usage = cli._SUBS["set mcp"].error
    enabled = pairs.parse(args.pairs, SET_KEYS, usage).get("enabled")
    if enabled not in (None, "true", "false"):
        usage("enabled is true or false")
    own = _own(scope, pname)
    base = own.get(name) or {}
    d = _definition_from_args(args, base)
    if d == base and not args.secret_from_env and enabled:
        return _set_enabled(scope, pname, name, enabled == "true")
    if name not in own:
        raise no_server(name, pname)
    if enabled:
        d["enabled"] = enabled == "true"
    if d == base and not args.secret_from_env:
        print("unchanged (nothing to change: pass enabled=true|false, --command, --url, --arg, --env, ... )")
        return 0
    _validated(name, merged(name, d, pname))
    _write(scope, pname, [*_path(scope), name], d, drop=_gone(base, d))
    _store_secrets(args, scope, pname, _secret_vars(d) if (args.secret_env or args.secret_header
                                                           or args.secret_from_env) else [])
    mcp_health_cli.after_change(args, name, pname)
    return 0


def _users(name: str, pname: str) -> list[str]:
    wf, _ = _workflow(pname)
    return [st.id for st in wf.stages if name in [u.server for u in mcp_mod.parse_uses(st.id, st.mcp)]]


def delete_mcp(args) -> int:
    scope, pname = cli_scope.scope(args)
    name = _need_name(args)
    if name not in _own(scope, pname):
        raise no_server(name, pname)
    projs = [pname] if pname else config_mod.projects()
    for p in projs:
        if pname is None and name in _own("project", p):
            continue  # the project defines its own entry; the machine-wide one is not what it uses
        used = _users(name, p)
        if used:
            raise cli_scope.fail(f"{name} is assigned to stage(s) {', '.join(used)} of project {p}; unassign first "
                        f"(`koi set workflow --stage STAGE mcp=... -p {p}` without {name})")
    if args.dry_run:
        print(f"would remove {name} ({f'project {pname}' if pname else 'machine-wide'}); no stage uses it")
        return 0
    _write(scope, pname, [*_path(scope), name], delete=True)
    print(f"removed {name}. Secret values in the .env files are left as they are.")
    return 0


def _set_enabled(scope: str, pname: str | None, name: str, on: bool) -> int:
    """Only the flag. A project may set it for a machine-wide server too: that entry then holds nothing else."""
    if name not in _own(scope, pname) and not (pname and name in _own("global_default", None)):
        raise cli_scope.fail(f"no server {name!r} (see `koi get mcp`)")
    _write(scope, pname, [*_path(scope), name, "enabled"], on)
    return 0


def _workflow(pname: str):
    present, raw = settings.read_path("project", pname, ["workflow"])
    return w.parse_workflow(raw if present else None), (raw if present else None)
