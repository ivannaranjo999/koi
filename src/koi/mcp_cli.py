"""`koi mcp`: manage the MCP server registry from the terminal (T-192).

Servers live in `mcp.servers` of the project file (`-p NAME`) or, without -p, under `defaults:` in config/koi.yaml
(machine-wide). Edits go through koi.yamledit so comments survive. Secret VALUES go only to `secrets.env`
(machine-wide) or `projects/<n>.env`, mode 600; they are asked with a hidden prompt (or `--secret-from-env`)
and never printed or put in yaml. Assigning a `writes_outside_repo` server to a stage needs human approval.
"""
from __future__ import annotations

import copy
import dataclasses
import getpass
import os
import sys
from pathlib import Path
from typing import Any

from koi import config as config_mod, mcp as mcp_mod, mcp_health_cli, prompt, settings, workflow as w, yamledit

ACTIONS = ("list", "add", "edit", "remove", "enable", "disable", "assign", "import", "test", "status")
_STAGE_DEFAULTS = {f.name: f.default for f in dataclasses.fields(w.Stage) if f.default is not dataclasses.MISSING}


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
    from koi import cli

    cli._changed(settings.write_file(scope, pname, new), None, scope)


def _secret_files(scope: str, pname: str | None) -> tuple[str, str | None]:
    return ("secret_project", pname) if scope == "project" else ("secret_shared", None)


def _secret_is_set(pname: str | None, var: str) -> bool:
    for sc, n in ([("secret_project", pname)] if pname else []) + [("secret_shared", None)]:
        p = settings.file_for(sc, n)
        if p.exists() and config_mod.parse_dotenv(p.read_text()).get(var):
            return True
    return False


def _store_secrets(args, scope: str, pname: str | None, names: list[str]) -> None:
    """Ask for (or read from the environment) each secret value and write it to the env file. Never echoes."""
    if not names:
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
            text = yamledit.env_set(text, var, value)
        except ValueError as e:
            raise _fail(f"{var}: {e}")
        changed = True
    if changed:
        yamledit.backup(settings.file_for(sc, n))
        yamledit.atomic_write(settings.file_for(sc, n), text, mode=0o600)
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
    if not eff:
        print("no MCP servers defined (add one with `koi mcp add NAME ...`)")
        return 0
    for name in sorted(eff):
        origin = " + ".join(k for k, v in mine.items() if name in v)
        try:
            s = mcp_mod.validate_server(name, eff[name])
        except ValueError as e:
            print(f"{name}  [{origin}]  INVALID: {e}")
            continue
        what = s.command + (" " + " ".join(s.args) if s.args else "") if s.transport == "stdio" else s.url
        flags = ["enabled" if s.enabled else "disabled"]
        if s.writes_outside_repo:
            flags.append("writes outside repo; approved for: " + (", ".join(s.approved_stages) or "no stage"))
        print(f"{name}  [{origin}]  {s.transport}  {what}  ({'; '.join(flags)})")
        if s.description:
            print(f"    {s.description}")
        for v in s.secret_env:
            print(f"    secret env {v}: {'set' if _secret_is_set(pname, v) else 'missing'}")
        for h, v in s.secret_headers.items():
            print(f"    secret header {h} <- {v}: {'set' if _secret_is_set(pname, v) else 'missing'}")
    if pname:
        wf, _ = _workflow(pname)
        for st in wf.stages:
            if st.mcp:
                uses = [u.server for u in mcp_mod.parse_uses(st.id, st.mcp)]
                print(f"stage {st.id}: {', '.join(uses)}")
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


def _materialize(wf: w.Workflow, raw) -> list[dict]:
    """The workflow as a list of stage dicts: the file's own list, or the preset's stages without default values."""
    if isinstance(raw, list):
        return copy.deepcopy(raw)
    out = []
    for st in wf.stages:
        d = {k: v for k, v in dataclasses.asdict(st).items()
             if k in ("id", "on_pass", "on_fail") or v != _STAGE_DEFAULTS.get(k)}
        if not d.get("mcp"):
            d.pop("mcp", None)
        out.append(d)
    return out


def cmd_assign(args) -> int:
    from koi import cli

    pname = getattr(args, "project", None)
    if not pname:
        try:
            pname = cli._project_name(args)
        except Exception:
            raise _fail("koi mcp assign STAGE [SERVER ...]: needs a project (-p NAME or run inside its repo): "
                        "stages belong to the project's workflow")
    elif not config_mod.exists(pname):
        raise _fail(f"no project named {pname!r} (run `koi init`)")
    if not args.names:
        raise _fail("koi mcp assign: missing STAGE (usage: koi mcp assign STAGE [SERVER ...]; no server clears the stage)")
    stage_id, wanted = args.names[0], list(dict.fromkeys(args.names[1:]))
    wf, raw = _workflow(pname)
    if stage_id not in wf.ids:
        raise _fail(f"unknown stage {stage_id!r} in project {pname} (stages: {', '.join(wf.ids)})")
    eff = _effective(pname)
    unknown = [n for n in wanted if n not in eff]
    if unknown:
        raise _fail(f"unknown server(s): {', '.join(unknown)} (see `koi mcp list`)")
    # approval gate: writes_outside_repo servers need a human yes for this stage
    need = []
    for n in wanted:
        d = eff[n]
        if d.get("writes_outside_repo") and stage_id not in (d.get("approved_stages") or []):
            need.append(n)
    for n in need:
        if args.approve:
            ok = True
        elif prompt.interactive(args):
            ok = prompt.confirm(f"{n} can write outside the repository. Allow it in stage {stage_id!r} of {pname}?", False)
        else:
            ok = False
        if not ok:
            raise _fail(f"{n} is marked writes_outside_repo: it may change things outside the repository, so a "
                        f"person must approve each stage. Run `koi mcp assign {stage_id} {' '.join(wanted)} -p {pname}` "
                        f"in a terminal and answer y, or pass --approve. Nothing was changed.")
    stages = _materialize(wf, raw)
    st = next(s for s in stages if str(s["id"]) == stage_id)
    old_items = {(i if isinstance(i, str) else i["server"]): i for i in (st.get("mcp") or [])}
    st["mcp"] = [old_items.get(n, n) for n in wanted]
    if not wanted:
        st.pop("mcp", None)
    text = settings._read("project", pname)
    for n in need:  # record the approval at project level (merged over a machine-wide definition)
        cur = list(_own("project", pname).get(n, {}).get("approved_stages") or eff[n].get("approved_stages") or [])
        text = yamledit.set_value(text, ["mcp", "servers", n, "approved_stages"], [*cur, stage_id])
    try:
        text = settings.block_text("project", pname, "workflow", stages, text=text)
        settings.check_text("project", pname, text)
    except ValueError as e:
        raise _fail(str(e))
    for n in need:
        print(f"approved {n} for stage {stage_id} in project {pname}")
    target = settings.file_for("project", pname)
    if text == target.read_text():
        print("unchanged (already that assignment)")
        return 0
    cli._changed(settings.write_file("project", pname, text), None, "project")
    return 0


def _import_repo(pname: str | None) -> Path:
    if pname:
        ok, v = settings.read_path("project", pname, ["project", "repo"])
        if ok and isinstance(v, str):
            return Path(v).expanduser()
    return Path.cwd()


def _pick(args, cands: list[dict]) -> list[dict]:
    """The candidates the user chose: by NAME arguments, or by number at a prompt. Never "all"."""
    if args.names:
        chosen, seen = [], set()
        for n in args.names:
            hit = next((c for c in cands if c["name"] == n), None)
            if hit is None:
                raise _fail(f"no candidate named {n!r} (run `koi mcp import` to see them)")
            if n not in seen:
                seen.add(n)
                chosen.append(hit)
        return chosen
    if not prompt.interactive(args):
        print("nothing imported: name the servers to copy (koi mcp import NAME ...), or run in a terminal to pick.")
        return []
    while True:
        a = prompt.ask("Numbers to import, e.g. 1,3 (empty = none)")
        if not a:
            return []
        try:
            idx = [int(x) for x in a.replace(",", " ").split()]
        except ValueError:
            idx = []
        if idx and all(1 <= i <= len(cands) for i in idx):
            return [cands[i - 1] for i in dict.fromkeys(idx)]
        print(f"  please enter numbers from 1 to {len(cands)}")


def cmd_import(args) -> int:
    from koi import mcp_import

    scope, pname = _scope(args)
    found, notes = mcp_import.discover(_import_repo(pname), Path.home(), getattr(args, "from_file", None))
    for n in notes:
        print(f"note: {n}", file=sys.stderr)
    if not found:
        print("no MCP servers found in .mcp.json, ~/.claude.json, ~/.claude/settings.json or ~/.codex/config.toml")
        return 0
    taken = _own(scope, pname)
    for i, c in enumerate(found, 1):
        s = c["server"]
        what = s["command"] + (" " + " ".join(s.get("args", [])) if s.get("args") else "") if "command" in s else s["url"]
        sec = len(s.get("secret_env", [])) + len(s.get("secret_headers", {}))
        print(f"{i}) {c['name']}  [{c['source']}]  {what}" + (f"  ({sec} secret(s))" if sec else "")
              + ("  (already defined here, will be skipped)" if c["name"] in taken else ""))
    chosen = _pick(args, found)
    done, secrets = [], {}
    for c in chosen:
        if c["name"] in taken or c["name"] in done:
            print(f"skipped {c['name']}: already defined at this level")
            continue
        clash = [v for v, val in c["secrets"].items() if secrets.get(v, val) != val]
        if clash:
            print(f"skipped {c['name']}: {', '.join(clash)} has a different value in another picked server "
                  f"(import them one at a time, or set the names apart)", file=sys.stderr)
            continue
        _validated(c["name"], c["server"])
        _write(scope, pname, [*_path(scope), c["name"]], c["server"])
        done.append(c["name"])
        for var, val in c["secrets"].items():
            secrets[var] = val
    if done:
        print(f"imported (disabled, not assigned to any stage): {', '.join(done)}. "
              f"Review, then `koi mcp enable NAME` and `koi mcp assign STAGE NAME`.")
    _import_secrets(args, scope, pname, secrets)
    return 0


def _import_secrets(args, scope: str, pname: str | None, secrets: dict[str, str]) -> None:
    """Store secret values found in the personal configs, only after a person confirms (prompt or --store-secrets)."""
    if not secrets:
        return
    sc, n = _secret_files(scope, pname)
    new = {k: v for k, v in secrets.items() if not _secret_is_set(pname, k)}
    for k in secrets.keys() - new.keys():
        print(f"note: {k} already has a value; left as it is", file=sys.stderr)
    if not new:
        return
    where = settings.file_for(sc, n)
    if not getattr(args, "store_secrets", False):
        if not prompt.interactive(args) or not prompt.confirm(
                f"Copy the value(s) of {', '.join(new)} into {where} (mode 600; never shown)?", False):
            print(f"secret values not copied; set {', '.join(new)} yourself "
                  f"(`koi mcp edit NAME --secret-from-env VAR`, or --store-secrets next time).", file=sys.stderr)
            return
    text = settings._read(sc, n)
    try:
        for k, v in new.items():
            text = yamledit.env_set(text, k, v)
    except ValueError as e:
        raise _fail(str(e))
    yamledit.backup(where)
    yamledit.atomic_write(where, text, mode=0o600)
    print(f"saved {len(new)} secret value(s) to {where} (mode 600; values are never shown)")


def run(args) -> int:
    if args.action is None:
        from koi import cli

        cli._missing("mcp", f"action (one of {', '.join(ACTIONS)})")
    if args.action in ("list",) and args.names:
        raise _fail("koi mcp list takes no arguments")
    if args.action in ("test", "status"):
        return getattr(mcp_health_cli, f"cmd_{args.action}")(args)
    return globals()[f"cmd_{args.action}"](args)
