"""Command handlers: koi role, koi get roles and koi describe role."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from koi import cli, config as config_mod, paths, textfmt
from koi.commands import config_cmd
from koi.commands import from_file
from koi.things import output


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


def _in_use(role: str, path: Path, builtin: str | None) -> tuple[str, str] | None:
    """(where the prompt in use comes from, its text); None (and says so) when the project has no such role."""
    if path.is_file():
        return f"this project's own prompt ({path})", path.read_text()
    if builtin is not None:
        return "the built-in prompt", builtin
    print(f"koi: no role {role!r} in this project (see `koi get roles`)", file=sys.stderr)
    return None


def get_roles(args) -> int:
    """`koi get roles`; with NAME the prompt in use on stdout, as it is, and where it comes from on stderr."""
    from koi import prompts

    if not args.name:
        rows = [{"name": n, "source": kind} for n, kind in prompts.list_roles(paths.project_roles_dir(config_cmd._project_name(args)))]
        if args.output:
            output.show(args.output, rows, ident=lambda r: r["name"])
        else:
            print(textfmt.table(["ROLE", "SOURCE"], [(r["name"], r["source"]) for r in rows]))
        return 0
    role, path = _role_file(args)
    found = _in_use(role, path, prompts.builtin_text(role))
    if found is None:
        return 1
    source, text = found
    if args.output:
        output.show(args.output, {"name": role, "source": prompts.role_kind(role, path.parent), "text": text},
                    ident=lambda r: r["name"])
        return 0
    print(f"{role}: {source}", file=sys.stderr)
    print(text, end="" if text.endswith("\n") else "\n")
    return 0


def describe_role(args) -> int:
    """Where the prompt comes from, the stages whose runs use it, and how it differs from the built-in."""
    from koi import prompts, skill_users

    role, path = _role_file(args)
    builtin = prompts.builtin_text(role)
    found = _in_use(role, path, builtin)
    if found is None:
        return 1
    try:
        stages = skill_users.stages_of_roles(config_mod.load(config_cmd._project_name(args), with_secrets=False).workflow).get(role)
        used = ", ".join(stages) if stages else "no stage of this project's workflow"
    except ValueError as e:
        used = f"not known, the settings do not load: {e}"
    print(textfmt.kv([("Role", role), ("Kind", prompts.role_kind(role, path.parent)), ("Source", found[0]),
                      ("Used in", used), ("Size", f"{len(found[1])} characters")]))
    print("\n" + textfmt.section("Difference from the built-in", _difference(role, path, builtin)))
    return 0


def _no_override(role: str) -> str:
    return f"{role} uses the built-in prompt (no override)"


def _difference(role: str, path: Path, builtin: str | None) -> str:
    """The built-in (or nothing, for a custom role) against the project's file."""
    import difflib

    if not path.exists():
        return _no_override(role)
    before = (builtin or "").splitlines(keepends=True)
    after = path.read_text().splitlines(keepends=True)
    text = "".join(difflib.unified_diff(before, after, fromfile=f"built-in/{role}.md", tofile=str(path)))
    return text.rstrip("\n") or f"{role}: the override is the same as the built-in"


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
    import shlex

    from koi import prompts

    if args.from_file and args.action != "set":
        cli._SUBS["role"].error("--from goes with set: koi role set NAME --from FILE")
    role, path = _role_file(args)
    builtin = prompts.builtin_text(role)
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
        if _in_use(role, path, builtin) is None:
            return 1
        print(_no_override(role))
        return 0
    if builtin is None and not args.yes:
        print(f"koi: {role} is a custom role with no built-in: resetting deletes it; add --yes to do it", file=sys.stderr)
        return 1
    path.unlink()
    print(f"reset {role}: {path} deleted, " + ("the built-in is used again" if builtin is not None else "the role is gone"))
    return 0
