"""`koi create mcp --import`: copy servers from personal MCP configs. Helpers of `mcp_cli` are called as `mcp_cli._x`."""
from __future__ import annotations

import sys
from pathlib import Path

from koi import cli_scope, envedit, filewrite, prompt, settings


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
                raise cli_scope.fail(f"no candidate named {n!r} (run `koi create mcp --import` to see them)")
            if n not in seen:
                seen.add(n)
                chosen.append(hit)
        return chosen
    if not prompt.interactive(args):
        print("nothing imported: name the servers to copy (koi create mcp --import NAME ...), or run in a terminal to pick.")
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


def import_mcp(args) -> int:
    from koi import mcp_cli, mcp_import

    scope, pname = cli_scope.scope(args)
    found, notes = mcp_import.discover(_import_repo(pname), Path.home(), getattr(args, "from_file", None))
    for n in notes:
        print(f"note: {n}", file=sys.stderr)
    if not found:
        print("no MCP servers found in .mcp.json, ~/.claude.json, ~/.claude/settings.json or ~/.codex/config.toml")
        return 0
    taken = mcp_cli._own(scope, pname)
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
        mcp_cli._validated(c["name"], c["server"])
        mcp_cli._write(scope, pname, [*mcp_cli._path(scope), c["name"]], c["server"])
        done.append(c["name"])
        for var, val in c["secrets"].items():
            secrets[var] = val
    if done:
        print(f"imported (disabled, not assigned to any stage): {', '.join(done)}. "
              f"Review, then `koi set mcp NAME enabled=true` and `koi set workflow --stage STAGE mcp=NAME`.")
    _import_secrets(args, scope, pname, secrets)
    return 0


def _import_secrets(args, scope: str, pname: str | None, secrets: dict[str, str]) -> None:
    """Store secret values found in the personal configs, only after a person confirms (prompt or --store-secrets)."""
    from koi import mcp_cli
    from koi.kai import inside

    if not secrets:
        return
    if inside.inside():
        print(f"note: {', '.join(secrets)} not copied: secrets are hidden from kAI; put them in "
              f"{settings.file_for(*mcp_cli._secret_files(scope, pname))} on your computer", file=sys.stderr)
        return
    sc, n = mcp_cli._secret_files(scope, pname)
    new = {k: v for k, v in secrets.items() if not mcp_cli._secret_is_set(pname, k)}
    for k in secrets.keys() - new.keys():
        print(f"note: {k} already has a value; left as it is", file=sys.stderr)
    if not new:
        return
    where = settings.file_for(sc, n)
    if not getattr(args, "store_secrets", False):
        if not prompt.interactive(args) or not prompt.confirm(
                f"Copy the value(s) of {', '.join(new)} into {where} (mode 600; never shown)?", False):
            print(f"secret values not copied; set {', '.join(new)} yourself "
                  f"(`koi set mcp NAME --secret-from-env VAR`, or --store-secrets next time).", file=sys.stderr)
            return
    text = settings._read(sc, n)
    try:
        for k, v in new.items():
            text = envedit.env_set(text, k, v)
    except ValueError as e:
        raise cli_scope.fail(str(e))
    filewrite.backup(where)
    filewrite.atomic_write(where, text, mode=0o600)
    print(f"saved {len(new)} secret value(s) to {where} (mode 600; values are never shown)")
