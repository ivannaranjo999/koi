"""Command handlers of the thing `role`: koi get, describe, set, edit and delete role."""
from __future__ import annotations

import sys
from pathlib import Path
from koi import cli, config as config_mod, paths, prompt, textfmt
from koi.commands import config_cmd, editor, from_file, pairs
from koi.things import output


def _role_file(args) -> tuple[str, Path]:
    """The checked role name and its file in this project's roles directory (a bad name is a usage error)."""
    from koi import prompts

    name = config_cmd._project_name(args)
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


KEYS = {"skills": "A,B: the skills its runs get instead of the list it has (empty: no list), machine-wide or with -p NAME for one project"}


def set_role(args) -> int:
    """`koi set role NAME --from FILE`, `--default` or `skills=A,B`."""
    usage = cli._SUBS["set role"].error
    new = pairs.parse(args.pairs, KEYS, usage, may_be_empty=KEYS)
    if (args.from_file is not None) + args.default + bool(new) != 1:
        usage("say one thing to change: --from FILE (- = standard input), --default, or skills=A,B")
    if new:
        from koi import skills_cli

        return skills_cli.set_role_skills(args, args.name, pairs.names(new["skills"]))
    role, path = _role_file(args)
    return _to_builtin(role, path) if args.default else _save(role, path, args.from_file)


def _save(role: str, path: Path, source: str) -> int:
    from koi import prompts

    try:
        text = prompts.check_role_text(from_file.read_text(source))
    except ValueError as e:
        print(f"koi: {role} was not changed: {e}", file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    print(f"saved {role} to {path} ({'replaces the built-in' if prompts.builtin_text(role) is not None else 'a custom role'}; "
          "used from its next run)")
    return 0


def _to_builtin(role: str, path: Path) -> int:
    from koi import prompts

    builtin = prompts.builtin_text(role)
    if not path.exists():
        if _in_use(role, path, builtin) is None:
            return 1
        print(_no_override(role))
        return 0
    if builtin is None:
        print(f"koi: {role} is a custom role with no built-in; to delete it: koi delete role {role}", file=sys.stderr)
        return 1
    path.unlink()
    print(f"reset {role}: {path} deleted, the built-in is used again")
    return 0


def edit_role(args) -> int:
    from koi import prompts

    role, path = _role_file(args)
    builtin = prompts.builtin_text(role)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(builtin or "")
        print(f"{'copied the built-in' if builtin is not None else 'new custom role'} {role} to {path}")
    rc = editor.run(path)
    if rc != 0:
        print(f"koi: the editor exited with {rc}", file=sys.stderr)
        return rc
    if not path.read_text().strip():
        undo = f"koi delete role {role}" if builtin is None else f"koi set role {role} --default"
        print(f"koi: {role} is empty: agents of this role get no instructions (edit it again or `{undo}`)", file=sys.stderr)
    return 0


def delete_role(args) -> int:
    """Delete a custom role; a built-in one can only go back to its own text."""
    from koi import prompts

    role, path = _role_file(args)
    if prompts.builtin_text(role) is not None:
        print(f"koi: {role} is built in and stays; to use its built-in prompt again: koi set role {role} --default", file=sys.stderr)
        return 1
    if _in_use(role, path, None) is None:
        return 1
    if not args.yes:
        if not prompt.interactive(args):
            print(f"koi: {role} is a custom role with no built-in: its text is lost; add -y to delete it", file=sys.stderr)
            return 1
        if not prompt.confirm(f"Delete the custom role {role}? Its text is lost ({path})", False):
            print("nothing was changed")
            return 1
    path.unlink()
    print(f"deleted {role}: {path} is gone")
    return 0
