"""`koi skill`: list, add, remove and assign skills from the terminal (T-243).

Works on the user skills folder (`config/skills/`, see `paths.skills_dir`) and on the `skills.roles` setting
(machine-wide under `defaults:` in koi.yaml, or per project with -p NAME). Edits go through koi.yamledit so
comments survive and the file is checked by the config loader before it is written. No network, no git
fetch, nothing is run. `list` shows each skill's token cost: `approx_tokens` is SKILL.md bytes / 4, what one
read costs; the per-run cost is measured elsewhere (T-231).
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from koi import config as config_mod, paths, prompts, settings, skills as sk, workflow as w, yamledit

ACTIONS = ("list", "add", "remove", "assign")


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


def _roles_path(scope: str) -> list[str]:
    return ["defaults", "skills", "roles"] if scope == "global_default" else ["skills", "roles"]


def _own_roles(scope: str, pname: str | None) -> dict:
    """The role -> names mapping written at this level (raw)."""
    ok, v = settings.read_path(scope, pname, _roles_path(scope))
    return dict(v) if ok and isinstance(v, dict) else {}


def _effective_roles(pname: str | None) -> dict:
    """Machine-wide roles with the project's lists replacing them per role (as the loader does)."""
    merged = dict(_own_roles("global_default", None))
    if pname:
        merged.update(_own_roles("project", pname))
    return merged


def _files(folder: Path) -> list[Path]:
    """Regular files of a skill folder, skipping caches and git data (what a run copies)."""
    out = []
    for p in folder.rglob("*"):
        rel = p.relative_to(folder).parts
        if p.is_file() and not p.is_symlink() and not any(part in sk.SKIP for part in rel):
            out.append(p)
    return out


def _folder_bytes(folder: Path) -> int:
    return sum(p.stat().st_size for p in _files(folder))


def cmd_list(args) -> int:
    if args.names:
        raise _fail("koi skill ls takes no arguments")
    scope, pname = _scope(args)
    roles = _effective_roles(pname)
    for folder in sorted(sk.user_dir().glob("*")):  # invalid user folders are skipped by discovery: say why
        if folder.name.startswith(".") or not folder.is_dir():
            continue
        for p in sk.problems(folder):
            print(f"koi: skipped user skill: {p}", file=sys.stderr)
    rows = []
    for name, s in sorted(sk.discover().items()):
        md = s.path / "SKILL.md"
        md_bytes = md.stat().st_size if md.is_file() else 0
        rows.append({
            "name": name,
            "source": s.source,
            "description": s.description,
            "roles": sorted(r for r, names in roles.items() if isinstance(names, list) and name in names),
            "skill_md_bytes": md_bytes,
            "approx_tokens": md_bytes // 4,
            "folder_bytes": _folder_bytes(s.path),
            "path": str(s.path),
        })
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    from koi import textfmt

    if not rows:
        return textfmt.empty("No skills (add one with koi skill add PATH).")
    print(textfmt.table(["NAME", "SOURCE", "ROLES", "TOKENS", "SIZE", "DESCRIPTION"],
                        [(r["name"], r["source"], ", ".join(r["roles"]) or "-", textfmt.human(r["approx_tokens"]),
                          textfmt.human(r["folder_bytes"], "B"), textfmt.plain(r["description"])) for r in rows],
                        flex=5, right=[3, 4]))
    where = f"project {pname}" if pname else "machine-wide (-p NAME for a project)"
    print(f"\nROLES: {where}. TOKENS: SKILL.md size / 4, loaded when a role uses the skill.", file=sys.stderr)
    return 0


def cmd_add(args) -> int:
    if len(args.names) != 1:
        raise _fail("koi skill add PATH: give one folder that holds SKILL.md")
    src = Path(args.names[0]).expanduser()
    if not src.is_dir():
        raise _fail(f"{src} is not a folder")
    src = src.resolve()
    errs = sk.problems(src)
    if not errs and not sk._description(src / "SKILL.md"):
        errs.append("SKILL.md needs a description: line in its front matter (a run lists it in the prompt)")
    if errs:
        raise _fail("; ".join(errs))
    root = paths.skills_dir()
    if src.is_relative_to(root.resolve()) or root.resolve().is_relative_to(src):
        raise _fail(f"that folder overlaps koi's skills folder ({root}); copy it somewhere else first")
    name = src.name
    dest = root / name
    if dest.exists() and not args.force:
        raise _fail(f"user skill {name!r} already exists in {root}; pass --force to replace it")
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".{name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns(*sk.SKIP), symlinks=True)
    if dest.exists():
        shutil.rmtree(dest)
    tmp.rename(dest)
    if (sk.bundled_dir() / name).is_dir():
        print(f"note: {name!r} overrides the bundled skill of the same name")
    print(f"added user skill {name} ({len(_files(dest))} files) to {dest}")
    print(f"give it to a role: koi skill assign ROLE {name} [-p NAME]")
    return 0


def _references(name: str) -> list[str]:
    """Where a skill name is still used: role lists (machine-wide or per project) and workflow stages."""
    out: list[str] = []
    scopes = [("global_default", None, "machine-wide")] + [("project", p, f"project {p}") for p in config_mod.projects()]
    for scope, pname, label in scopes:
        try:
            ok, roles = settings.read_path(scope, pname, _roles_path(scope))
        except ValueError:
            roles, ok = None, False
        if ok and isinstance(roles, dict):
            out += [f"role {r} ({label})" for r, names in roles.items() if isinstance(names, list) and name in names]
        if pname:
            try:
                present, raw = settings.read_path("project", pname, ["workflow"])
                stages = w.parse_workflow(raw if present else None).stages
            except Exception:  # noqa: BLE001 - a broken workflow is reported by `koi workflow show`
                continue
            out += [f"stage {st.id} ({label})" for st in stages if name in (st.skills or [])]
    return out


def cmd_remove(args) -> int:
    if len(args.names) != 1:
        raise _fail("koi skill rm NAME: give one user skill's name (see `koi skill ls`)")
    name = args.names[0]
    if not sk.NAME_RE.match(name):
        raise _fail(f"skill name {name!r} must match [a-z0-9-]+")
    target = paths.skills_dir() / name
    bundled = (sk.bundled_dir() / name).is_dir()
    if not target.is_dir() or target.is_symlink():
        if bundled:
            raise _fail(f"{name!r} is a bundled skill and ships with koi; stop a role getting it with "
                        f"`koi skill assign ROLE ...` without it")
        raise _fail(f"no user skill {name!r} in {paths.skills_dir()}")
    refs = _references(name)
    if refs and not bundled:
        raise _fail(f"{name!r} is still used by {'; '.join(refs)}; unassign it there first "
                    f"(`koi skill assign ROLE ...` without it, or `koi workflow edit`). Nothing was removed.")
    shutil.rmtree(target)
    print(f"removed user skill {name}")
    if bundled:
        print(f"the bundled {name} is used again")
    return 0


def cmd_assign(args) -> int:
    scope, pname = _scope(args)
    names = list(args.names)
    if not names:
        raise _fail("koi skill assign ROLE [NAME ...] [-p NAME] [--clear]: missing ROLE")
    role, wanted = names[0], list(dict.fromkeys(names[1:]))
    try:
        prompts.check_role_name(role)
    except ValueError as e:
        raise _fail(str(e))
    if args.clear and wanted:
        raise _fail("koi skill assign --clear takes only ROLE (it removes the role's list)")
    if not args.clear and not wanted:
        raise _fail(f"koi skill assign {role}: give skill names (see `koi skill ls`), or --clear to remove the list")
    errs = sk.check_names(f"skills.roles.{role}", wanted) if wanted else []
    if errs:
        raise _fail("; ".join(errs))
    try:
        text = settings._read(scope, pname)
        roles = _own_roles(scope, pname)
    except ValueError as e:
        raise _fail(str(e))
    path = _roles_path(scope)
    if args.clear:
        if role not in roles:
            print("unchanged (no skills set for that role here)")
            return 0
        new = settings._prune_empty(yamledit.delete_key(text, [*path, role]), path)
    else:
        new = yamledit.set_value(text, [*path, role], wanted)
    if new == text:
        print("unchanged (already that assignment)")
        return 0
    try:
        settings.check_text(scope, pname, new)
    except ValueError as e:
        raise _fail(str(e))
    from koi import cli

    cli._changed(settings.write_file(scope, pname, new), settings.find("skills.roles"), scope)
    return 0


def run(args) -> int:
    if args.action is None:
        from koi import cli

        short = {"list": "ls", "remove": "rm"}
        cli._missing(getattr(args, "cmd", None) or "skills", f"action (one of {', '.join(short.get(a, a) for a in ACTIONS)})")
    return globals()[f"cmd_{args.action}"](args)
