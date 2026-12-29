"""Command handlers: koi role."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from koi import paths
from koi import cli
from koi.commands import config_cmd
from koi.commands import from_file


def _role_file(args) -> tuple[str, Path]:
    """The checked role name and its file in this project's roles directory (a bad name is a usage error)."""
    from koi import prompts

    name = config_cmd._project_name(args)
    if not args.name:
        cli._missing("role", "NAME")
    try:
        role = prompts.check_role_name(args.name)
    except ValueError as e:
        raise SystemExit(f"koi: {e}")
    return role, paths.project_roles_dir(name) / f"{role}.md"


def _role_show(role: str, path: Path, builtin: str | None) -> int:
    """The prompt in use on stdout, as it is; where it comes from on stderr."""
    if path.is_file():
        source, text = f"this project's own prompt ({path})", path.read_text()
    elif builtin is not None:
        source, text = "the built-in prompt", builtin
    else:
        print(f"koi: no role {role!r} in this project (see `koi role ls`)", file=sys.stderr)
        return 1
    print(f"{role}: {source}", file=sys.stderr)
    print(text, end="" if text.endswith("\n") else "\n")
    return 0


def _role_set(role: str, path: Path, builtin: str | None, source: str | None) -> int:
    from koi import prompts

    if not source:
        cli._missing("role", "--from FILE (- = standard input)")
    try:
        text = prompts.check_role_text(from_file.read_text(source))
    except ValueError as e:
        print(f"koi: {role} was not changed: {e}", file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    print(f"saved {role} to {path} ({'replaces the built-in' if builtin is not None else 'a custom role'}; "
          "used from its next run)")
    return 0


def cmd_role(args) -> int:
    import difflib
    import shlex

    from koi import prompts

    if args.from_file and args.action != "set":
        cli._SUBS["role"].error("--from goes with set: koi role set NAME --from FILE")
    if args.action == "list":
        rows = prompts.list_roles(paths.project_roles_dir(config_cmd._project_name(args)))
        width = max(len(n) for n, _ in rows)
        print(f"{'ROLE':<{width}}  SOURCE")
        for name, kind in rows:
            print(f"{name:<{width}}  {kind}")
        return 0

    role, path = _role_file(args)
    builtin = prompts.builtin_text(role)
    if args.action == "show":
        return _role_show(role, path, builtin)
    if args.action == "set":
        return _role_set(role, path, builtin, args.from_file)
    if args.action == "edit":
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(builtin or "")
            print(f"{'copied the built-in' if builtin is not None else 'new custom role'} {role} to {path}")
        editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
        rc = subprocess.call([*editor, str(path)])
        if rc != 0:
            print(f"koi: the editor exited with {rc}", file=sys.stderr)
            return rc
        if not path.read_text().strip():
            print(f"koi: {role} is empty: agents of this role get no instructions (edit it again or `koi role reset {role}`)",
                  file=sys.stderr)
        return 0
    if not path.exists():
        if builtin is None:
            print(f"koi: no role {role!r} in this project (see `koi role list`)", file=sys.stderr)
            return 1
        print(f"{role} uses the built-in prompt (no override)")
        return 0
    if args.action == "reset":
        if builtin is None and not args.yes:
            print(f"koi: {role} is a custom role with no built-in: resetting deletes it; add --yes to do it",
                  file=sys.stderr)
            return 1
        path.unlink()
        print(f"reset {role}: {path} deleted, " + ("the built-in is used again" if builtin is not None else "the role is gone"))
        return 0
    # diff: the built-in (or nothing, for a custom role) against the project's file
    before = (builtin or "").splitlines(keepends=True)
    after = path.read_text().splitlines(keepends=True)
    text = "".join(difflib.unified_diff(before, after, fromfile=f"built-in/{role}.md", tofile=str(path)))
    print(text or f"{role}: the override is the same as the built-in")
    return 0
