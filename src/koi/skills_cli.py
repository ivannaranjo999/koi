"""`koi skill` (add, remove, assign), `koi get skills` and `koi describe skill`: skills from the terminal (T-243).

Works on the user skills folder (`config/skills/`, see `paths.skills_dir`) and on the `skills.roles` setting
(machine-wide under `defaults:` in koi.yaml, or per project with -p NAME). Edits go through koi.yamledit so
comments survive and the file is checked by the config loader before it is written. `add` is in
`koi.skills_add`; who gets a skill and how many runs opened it comes from `koi.skill_users`.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from koi import config as config_mod, paths, prompts, settings, skill_users, skills as sk, textfmt, ui_work, workflow as w, yamledit
from koi.things import output
from koi.skills_add import cmd_add, fail as _fail  # noqa: F401 (cmd_add: called by name in `run`)

ACTIONS = ("add", "remove", "assign")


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


def _load(args) -> list[dict]:
    """The rows of all skills, or of `args.name`; what is wrong with folders and projects goes to stderr."""
    _, pname = _scope(args)
    for folder in sorted(sk.user_dir().glob("*")):  # invalid user folders are skipped by discovery: say why
        if folder.name.startswith(".") or not folder.is_dir():
            continue
        for p in sk.problems(folder):
            print(f"koi: skipped user skill: {p}", file=sys.stderr)
    cfgs, bad = skill_users.projects(pname)
    for problem in bad:
        print(f"koi: {problem}", file=sys.stderr)
    rows = _rows({cfg.name: skill_users.of_project(cfg) for cfg in cfgs}, skill_users.recent(cfgs))
    if args.name:
        rows = [r for r in rows if r["name"] == args.name]
        if not rows:
            raise _fail(f"no skill {args.name!r} (see `koi get skills`)")
    return rows


def _notes(rows: list[dict]) -> list[str]:
    notes = [_guide_note(r) for r in rows if r["design_guide"]]
    notes += [f"{r['name']}: assigned to {', '.join(roles)}, but no run in {project} gives it to that role "
              f"(koi -p {project} get workflow)" for r in rows for project, roles in r["idle"].items()]
    return notes + [f"{r['name']}: from {r['from']}" for r in rows if r["from"]]


def get_skills(args) -> int:
    rows = _load(args)
    if args.output:
        output.show(args.output, rows[0] if args.name else rows, ident=lambda r: r["name"])
        return 0
    if not rows:
        return textfmt.empty("No skills (add one with koi skill add PATH or a GitHub address).")
    print(textfmt.table(["NAME", "FROM", "USED BY", "RUNS", "OPENED", "TOKENS", "SIZE", "DESCRIPTION"],
                        [(r["name"], _from(r), skill_users.words(_used_by(r)), *_counts(r),
                          textfmt.human(r["approx_tokens"]), textfmt.human(r["folder_bytes"], "B"),
                          textfmt.plain(r["description"])) for r in rows],
                        flex=7, right=[3, 4, 5, 6], wrap=[2]))
    if notes := _notes(rows):
        print("\n" + "\n".join(notes))
    pname = getattr(args, "project", None)
    where = f"project {pname}" if pname else "all projects (-p NAME for one)"
    print(f"\nUSED BY: the roles whose runs get it, in {where}; every UI ticket: in the prompt of its coding runs. "
          f"RUNS: runs that got it in the last {skill_users.RECENT_DAYS} days; OPENED: those that read it (? = not known). "
          "TOKENS: SKILL.md size / 4, loaded when a run opens it.", file=sys.stderr)
    return 0


def describe_skill(args) -> int:
    """One skill: who gets it, how many runs opened it, and its files."""
    [r] = _load(args)
    folder = Path(r["path"])
    runs, opened = _counts(r)
    print(textfmt.kv([
        ("Name", r["name"]), ("Description", textfmt.plain(r["description"])), ("From", _from(r)), ("Folder", folder),
        ("Used by", skill_users.words(_used_by(r))),
        ("Runs", f"none recorded in the last {skill_users.RECENT_DAYS} days" if runs == "-" else
         f"{runs} got it in the last {skill_users.RECENT_DAYS} days, {opened} opened it"),
        ("Size", f"{textfmt.human(r['folder_bytes'], 'B')}, SKILL.md about {textfmt.human(r['approx_tokens'])} tokens")]))
    if notes := _notes([r]):
        print("\n" + "\n".join(notes))
    print("\n" + textfmt.section("Files", textfmt.table(
        ["FILE", "SIZE"], [(p.relative_to(folder), textfmt.human(p.stat().st_size, "B")) for p in sorted(sk.files(folder))], right=[1])))
    return 0


def _from(row: dict) -> str:
    return "built in" if row["built_in"] else "yours"


def _used_by(row: dict) -> dict[str, list[str]]:
    """project -> who gets the skill there, in words."""
    guide = row["design_guide"]
    return {p: gets + (["every UI ticket"] if guide.get(p) else ["off"] if p in guide and not gets else [])
            for p, gets in row["projects"].items()}


def _counts(row: dict) -> tuple:
    """RUNS and OPENED. The text of the design guide is in the prompt: only runs that also got its folder count."""
    if row["design_guide"] and not row["runs"]:
        return "-", "-"
    return row["runs"], "?" if row["runs"] and row["runs"] == row["unknown"] else row["opened"]


def _guide_note(row: dict) -> str:
    if row["built_in"]:
        return ui_work.BUILT_IN
    if ui_work.guide_folder() == ui_work.BUNDLED:
        return f"{row['name']}: your SKILL.md has no text, so UI tickets get koi's built-in design guide"
    return f"{row['name']}: your skill replaces koi's built-in design guide"


def _rows(users: dict[str, dict], counts: dict) -> list[dict]:
    """One row per skill, with the design guide koi ships unless the user has their own.
    `users`: project -> skill -> `skill_users.Users`."""
    known = sk.discover()
    built_in = bool(users) and ui_work.GUIDE not in known
    if built_in:
        known[ui_work.GUIDE] = sk.load(ui_work.BUNDLED)
    rows = []
    for name, s in sorted(known.items()):
        md_bytes = (s.path / "SKILL.md").stat().st_size
        mine = {project: u[name] for project, u in users.items() if name in u}
        runs, opened, unknown = counts.get(name, (0, 0, 0))
        rows.append({
            "name": name,
            "description": s.description,
            "roles": sorted({r for u in mine.values() for r in u.roles}),
            "projects": {project: mine[project].gets if project in mine else [] for project in users},
            "built_in": built_in and name == ui_work.GUIDE,
            "design_guide": {project: u.guide for project, u in mine.items() if u.guide is not None},
            "idle": {project: u.idle for project, u in mine.items() if u.idle},
            "runs": runs, "opened": opened, "unknown": unknown,
            "skill_md_bytes": md_bytes,
            "approx_tokens": md_bytes // 4,
            "folder_bytes": sum(p.stat().st_size for p in sk.files(s.path)),
            "path": str(s.path),
            "from": sk.source(s.path),
        })
    return rows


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
            except Exception:  # noqa: BLE001 - a broken workflow is reported by `koi get workflow`
                continue
            out += [f"stage {st.id} ({label})" for st in stages if name in (st.skills or [])]
    return out


def cmd_remove(args) -> int:
    if len(args.names) != 1:
        raise _fail("koi skill rm NAME: give one user skill's name (see `koi get skills`)")
    name = args.names[0]
    if not sk.NAME_RE.match(name):
        raise _fail(f"skill name {name!r} must match [a-z0-9-]+")
    target = paths.skills_dir() / name
    if name == ui_work.GUIDE and not target.exists():
        raise _fail(ui_work.BUILT_IN)
    if not target.is_dir() or target.is_symlink():
        raise _fail(f"no user skill {name!r} in {paths.skills_dir()}")
    refs = _references(name)
    if refs:
        raise _fail(f"{name!r} is still used by {'; '.join(refs)}; unassign it there first "
                    f"(`koi skill assign ROLE ...` without it, or `koi workflow edit`). Nothing was removed.")
    shutil.rmtree(target)
    print(f"removed user skill {name}" + ("; koi's built-in one takes its place" if name == ui_work.GUIDE else ""))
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
        raise _fail(f"koi skill assign {role}: give skill names (see `koi get skills`), or --clear to remove the list")
    if ui_work.GUIDE in wanted and ui_work.GUIDE not in sk.discover():
        raise _fail(ui_work.BUILT_IN)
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

        short = {"remove": "rm"}
        cli._missing("skill", f"action (one of {', '.join(short.get(a, a) for a in ACTIONS)})")
    return globals()[f"cmd_{args.action}"](args)
