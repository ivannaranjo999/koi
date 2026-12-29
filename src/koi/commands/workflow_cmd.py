"""Command handlers: koi get, set and edit workflow; koi mcp and koi skill. One stage alone is changed in `stage_set`."""
from __future__ import annotations

import sys
from typing import Sequence
from koi import ops
from koi import workflow as w
from koi import cli
from koi.commands import config_cmd, editor, from_file, pairs
from koi.things import output


def _workflow_problems(raw) -> tuple[w.Workflow | None, list[str]]:
    """(workflow, errors) for a project file's `workflow:` value (None = absent = default)."""
    try:
        wf = w.parse_workflow(raw)
    except ValueError as e:
        return None, [str(e)]
    return wf, w.validate(wf)


def _workflow_table(wf: w.Workflow) -> str:
    rows = [("STAGE", "LABEL", "TITLE", "KIND", "ROLES", "ON PASS", "ON FAIL", "MODEL", "TOOL")]
    for s in wf.stages:
        rows.append((s.id, w.lane_label(s.id, wf), s.title, s.kind, ",".join(s.roles) or "-", s.on_pass, s.on_fail, s.model,
                     s.tool or "-"))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(c.ljust(widths[i]) for i, c in enumerate(r)).rstrip() for r in rows]
    for s in wf.stages:
        if s.kind == "approve":
            lines.append(f"{s.id} (when: {s.when or 'all'}) asks for your OK about {s.asks_about}"
                         + ("; checklist:" if s.checklist else ""))
            lines += [f"  - {item}" for item in s.checklist or []]
    return "\n".join(lines)


# Stage keys the table has no column for: a change of one of them is written out below the tables.
_KEYS_NOT_IN_TABLE = ("tools", "command", "max_turns", "max_loops", "skills", "mcp")


def _other_changes(old: w.Workflow, new: w.Workflow) -> list[str]:
    """One line per changed key the table does not show; a new stage is compared with the defaults."""
    import json

    def word(value) -> str:
        return "not set" if value is None else json.dumps(value, ensure_ascii=False, default=str)

    lines = []
    for st in new.stages:
        before = old.get(st.id) or w.Stage(id=st.id)
        for key in _KEYS_NOT_IN_TABLE:
            a, b = getattr(before, key), getattr(st, key)
            if a != b:
                lines.append(f"  {st.id}: {key} {word(b)} (before: {word(a)})")
    return lines


def _workflow_change_text(old: w.Workflow, new: w.Workflow) -> str:
    """The steps before and after a change: what `--dry-run` shows and what the saving command prints."""
    if old.stages == new.stages:
        return f"the steps stay the same ({old.name} -> {new.name}):\n{_workflow_table(new)}"
    lines = [f"before ({old.name}):", _workflow_table(old), "", f"after ({new.name}):", _workflow_table(new)]
    other = _other_changes(old, new)
    if other:
        lines += ["", "also changed:", *other]
    return "\n".join(lines)


def get_workflow(args) -> int:
    return _workflow_data(args) if args.output else _workflow_text(args)


def _workflow_text(args) -> int:
    from koi import settings

    name = config_cmd._project_name(args)
    present, raw = settings.read_path("project", name, ["workflow"])
    if not present or raw is None:
        source = "default (the file has no workflow: key)"
    elif isinstance(raw, str):
        source = f"the preset {raw}"
    else:
        source = "custom (a list of stages in the project file)"
    wf, errors = _workflow_problems(raw if present else None)
    print(f"project {name}: workflow is {source}")
    if wf is not None:
        print(_workflow_table(wf))
    if errors:
        print("validation: invalid", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    print("validation: ok")
    return 0


def _workflow_data(args) -> int:
    """`-o yaml`: every key of every stage, as `koi set workflow --from` reads it (a preset is written out as its
    stages). Where it comes from and what is wrong with it go to stderr."""
    from koi import settings

    name = config_cmd._project_name(args)
    present, raw = settings.read_path("project", name, ["workflow"])
    raw = raw if present else None
    wf, errors = _workflow_problems(raw)
    if wf is not None and not isinstance(raw, list):
        print(f"project {name}: the stages of the preset {raw or 'default'}", file=sys.stderr)
        raw = w.stage_list(wf, raw)
    if args.output != "id":
        output.show(args.output, raw)
    elif wf is not None:
        output.show("id", [{"id": s.id} for s in wf.stages])
    for e in errors:
        print(f"koi: invalid workflow: {e}", file=sys.stderr)
    return 1 if errors else 0


def _workflow_removal(args, name: str, old_raw, wf_new: w.Workflow) -> tuple[w.Workflow, list[str], list]:
    """(current workflow, removed stage ids, tickets to move). A refusal changes nothing and exits with the message of
    ops.workflow_removal."""
    old_wf, errors = _workflow_problems(old_raw)
    if old_wf is None or errors:
        raise SystemExit("koi: the current workflow is invalid, so removed stages cannot be checked: "
                         "fix it first (`koi get workflow`, `koi edit config`)")
    try:
        return old_wf, *ops.workflow_removal(name, old_wf, wf_new, args.move_to, "--move-to STAGE")
    except ValueError as e:
        raise SystemExit(f"koi: {e}")


def _workflow_apply(args, name: str, raw_new, wf_new: w.Workflow, base: str | None = None, notes: Sequence[str] = ()) -> int:
    """Write a new `workflow:` value. `base`: the project file with other changes of the same command (default: as it is);
    `notes`: lines printed when it is saved. Order: check the text (the whole project file must load), check removed
    stages, stop when a list has the steps the project has already, print the steps before and after, move the tickets (one log line each), write the file. A failed
    check writes nothing, and `--dry-run` stops before the first write."""
    from koi import settings

    present, old_raw = settings.read_path("project", name, ["workflow"])
    text = settings.block_text("project", name, "workflow", raw_new, text=base)
    target = settings.file_for("project", name)
    if text == (target.read_text() if target.exists() else ""):
        print("unchanged (already that workflow)")
        return 0
    settings.check_text("project", name, text)
    wf_old, removed, moving = _workflow_removal(args, name, old_raw if present else None, wf_new)
    if base is None and isinstance(raw_new, list) and wf_old.stages == wf_new.stages:
        # A preset written out as its stages stays the preset; naming a preset (raw_new is a text) is a change of its own.
        print("unchanged (the steps are the same)")
        return 0
    print(_workflow_change_text(wf_old, wf_new) + "\n")
    if getattr(args, "dry_run", False):  # only `set` has it
        for t in moving:
            print(f"would move {t.id} to {args.move_to}")
        print("dry run: nothing was saved")
        return 0
    for tid in ops.workflow_move(name, wf_new, removed, moving, args.move_to):
        print(f"moved {tid} to {args.move_to}")
    for line in notes:
        print(line)
    config_cmd._changed(settings.write_file("project", name, text), None, "project")
    return 0


def _unknown_roles(name: str, wf: w.Workflow) -> list[str]:
    """Roles no file exists for: a run of that stage could not start (the dashboard refuses them too)."""
    from koi import paths, prompts

    known = {n for n, _ in prompts.list_roles(paths.project_roles_dir(name))}
    return [f"stage {st.id}: unknown role {r!r} (see `koi get roles`)" for st in wf.stages for r in st.roles if r not in known]


def _from_file(args, name: str) -> int:
    """`koi set workflow --from FILE`: `edit` without an editor (same checks, same writer)."""
    import yaml

    text = from_file.read_text(args.from_file)
    try:
        value = yaml.safe_load(text)
        if value is None:
            raise ValueError("the workflow is empty: write a preset name or a list of stages")
        wf, errors = _workflow_problems(value)
        if wf is not None:
            errors = errors + _unknown_roles(name, wf)
        if not errors:
            return _workflow_apply(args, name, value, wf)
    except yaml.YAMLError as e:
        errors = [f"not valid YAML: {e}"]
    except (ValueError, TypeError) as e:
        errors = [str(e)]
    print("koi: the workflow was not changed:", file=sys.stderr)
    for e in errors:
        print(f"  - {e}", file=sys.stderr)
    return 1


def edit_workflow(args) -> int:
    import yaml

    from koi import settings

    name = config_cmd._project_name(args)
    present, raw = settings.read_path("project", name, ["workflow"])
    if not present or raw is None:
        raw = "default"
    body = raw + "\n" if isinstance(raw, str) else yaml.safe_dump(raw, default_flow_style=False,
                                                                 sort_keys=False, allow_unicode=True)
    header = (f"# koi workflow: a preset name ({', '.join(w.PRESETS)}) or a list of stages.\n"
              "# Saved only when it is valid. Tickets in a stage you remove need --move-to STAGE.\n")

    def save(text: str) -> int:
        try:
            value = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise ValueError(f"not valid YAML: {e}")
        if value is None:
            raise ValueError("the workflow is empty: write a preset name or a list of stages")
        wf, errors = _workflow_problems(value)
        if errors:
            raise ValueError("invalid workflow: " + "; ".join(errors))
        return _workflow_apply(args, name, value, wf)

    return editor.edit_text(args, f"{name}-workflow.yaml", header + body, save)


PRESET_HELP = {
    "default": "one builder session, a small diff review, merge (also without a `workflow:` key)",
    "design": "default, and design work waits for your OK before it merges",
}


def set_workflow(args) -> int:
    """A preset, a file, or keys of one stage."""
    from koi.commands import stage_set

    usage, words = cli._SUBS["set workflow"].error, args.words
    if args.stage is not None:
        if args.from_file is not None:
            usage("--from replaces the whole workflow; --stage ID changes keys of one stage")
        new = pairs.parse(words, stage_set.KEYS, usage, may_be_empty=("mcp",))
        if not new:
            usage("--stage ID needs what to change: " + " or ".join(f"{k}=..." for k in stage_set.KEYS))
        if args.approve and "mcp" not in new:
            usage("--approve goes with mcp=...")
        return stage_set.set_stage(args, config_cmd._project_name(args), args.stage, new)
    if args.approve:
        usage("--approve goes with --stage ID mcp=...")
    if any("=" in word for word in words):
        usage("KEY=VALUE is for one stage: koi set workflow --stage ID KEY=VALUE")
    if len(words) + (args.from_file is not None) != 1:
        usage("give a preset NAME or --from FILE (- = standard input), or change one stage with --stage ID")
    if args.from_file is not None:
        return _from_file(args, config_cmd._project_name(args))
    if words[0] not in w.PRESETS:
        usage(f"no preset {words[0]!r}\npresets:\n" + "\n".join(f"  {n:<8} {PRESET_HELP[n]}" for n in w.PRESETS))
    try:
        return _workflow_apply(args, config_cmd._project_name(args), words[0], w.preset(words[0]))
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1


def cmd_mcp(args) -> int:
    from koi import mcp_cli

    return mcp_cli.run(args)


def cmd_skills(args) -> int:
    from koi import skills_cli

    return skills_cli.run(args)
