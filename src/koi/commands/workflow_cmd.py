"""Command handlers: koi workflow, mcp, skills."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from koi import ops
from koi import prompt
from koi import workflow as w
from koi import cli
from koi.commands import config_cmd
from koi.commands import from_file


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


def cmd_workflow_show(args) -> int:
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


def cmd_workflow_yaml(args) -> int:
    """`koi workflow show --yaml`: every key of every stage, as `koi workflow set --from` reads it (a preset is
    written out as its stages). Where it comes from and what is wrong with it go to stderr."""
    import yaml

    from koi import mcp_assign_cli, settings

    name = config_cmd._project_name(args)
    present, raw = settings.read_path("project", name, ["workflow"])
    raw = raw if present else None
    wf, errors = _workflow_problems(raw)
    if wf is not None and not isinstance(raw, list):
        print(f"project {name}: the stages of the preset {raw or 'default'}", file=sys.stderr)
        raw = mcp_assign_cli._materialize(wf, raw)
    print(yaml.safe_dump(raw, default_flow_style=False, sort_keys=False, allow_unicode=True), end="")
    for e in errors:
        print(f"koi: invalid workflow: {e}", file=sys.stderr)
    return 1 if errors else 0


def _workflow_removal(args, name: str, old_raw, wf_new: w.Workflow) -> tuple[w.Workflow, list[str], list]:
    """(current workflow, removed stage ids, tickets to move). A refusal changes nothing and exits with the message of
    ops.workflow_removal."""
    old_wf, errors = _workflow_problems(old_raw)
    if old_wf is None or errors:
        raise SystemExit("koi: the current workflow is invalid, so removed stages cannot be checked: "
                         "fix it first (`koi workflow show`, `koi config edit`)")
    try:
        return old_wf, *ops.workflow_removal(name, old_wf, wf_new, args.move_to, "--move-to STAGE")
    except ValueError as e:
        raise SystemExit(f"koi: {e}")


def _workflow_apply(args, name: str, raw_new, wf_new: w.Workflow) -> int:
    """Write a new `workflow:` value. Order: check the text (the whole project file must load), check removed
    stages, print the steps before and after, move the tickets (one log line each), write the file. A failed
    check writes nothing, and `--dry-run` stops before the first write."""
    from koi import settings

    present, old_raw = settings.read_path("project", name, ["workflow"])
    text = settings.block_text("project", name, "workflow", raw_new)
    target = settings.file_for("project", name)
    if text == (target.read_text() if target.exists() else ""):
        print("unchanged (already that workflow)")
        return 0
    settings.check_text("project", name, text)
    wf_old, removed, moving = _workflow_removal(args, name, old_raw if present else None, wf_new)
    print(_workflow_change_text(wf_old, wf_new) + "\n")
    if args.dry_run:
        for t in moving:
            print(f"would move {t.id} to {args.move_to}")
        print("dry run: nothing was saved")
        return 0
    for tid in ops.workflow_move(name, wf_new, removed, moving, args.move_to):
        print(f"moved {tid} to {args.move_to}")
    config_cmd._changed(settings.write_file("project", name, text), None, "project")
    return 0


def cmd_workflow_preset(args) -> int:
    if args.arg not in w.PRESETS:
        cli._missing("workflow", f"NAME (one of {', '.join(w.PRESETS)})")
    return _workflow_apply(args, config_cmd._project_name(args), args.arg, w.preset(args.arg))


def cmd_workflow_stage_tool(args) -> int:
    """`koi workflow edit --stage ID --tool NAME`: set one stage's `tool:` without an editor. A preset is written
    out as its list of stages first. `--tool default` removes the key (the stage uses the project's `tool`)."""
    from koi import executors, mcp_assign_cli, mcp_cli

    name = config_cmd._project_name(args)
    try:
        wf, raw = mcp_cli._workflow(name)
    except ValueError as e:
        raise SystemExit(f"koi: the current workflow is invalid: {e}")
    stages = mcp_assign_cli._materialize(wf, raw)
    st = next((d for d in stages if isinstance(d, dict) and d.get("id") == args.stage), None)
    if st is None:
        raise SystemExit(f"koi: no stage {args.stage!r} (stages: {', '.join(wf.ids)})")
    tool = args.tool.strip()
    if tool == "default":
        st.pop("tool", None)
    elif tool not in executors.names() or tool == "human":
        raise SystemExit(f"koi: unknown tool {tool!r} (use {', '.join(n for n in executors.names() if n != 'human')}, or default)")
    else:
        st["tool"] = tool
    try:
        wf_new, errors = _workflow_problems(stages)
    except ValueError as e:
        raise SystemExit(f"koi: {e}")
    if errors:
        raise SystemExit("koi: invalid workflow: " + "; ".join(errors))
    try:
        return _workflow_apply(args, name, stages, wf_new)
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1


def _unknown_roles(name: str, wf: w.Workflow) -> list[str]:
    """Roles no file exists for: a run of that stage could not start (the dashboard refuses them too)."""
    from koi import paths, prompts

    known = {n for n, _ in prompts.list_roles(paths.project_roles_dir(name))}
    return [f"stage {st.id}: unknown role {r!r} (see `koi role ls`)" for st in wf.stages for r in st.roles if r not in known]


def cmd_workflow_set(args) -> int:
    """`koi workflow set --from FILE`: `edit` without an editor (same checks, same writer)."""
    import yaml

    name = config_cmd._project_name(args)
    if not args.from_file:
        cli._missing("workflow", "--from FILE (- = standard input)")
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


def cmd_workflow_edit(args) -> int:
    import shlex
    import shutil
    import tempfile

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
    original = header + body
    editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
    tmpdir = tempfile.mkdtemp(prefix="koi-workflow-")  # the editor gets a private copy, removed afterwards
    tmp = Path(tmpdir) / f"{name}-workflow.yaml"
    try:
        tmp.write_text(original)
        while True:
            rc = subprocess.call([*editor, str(tmp)])
            text = tmp.read_text()
            if rc != 0:
                print(f"koi: the editor exited with {rc}; nothing was changed", file=sys.stderr)
                return 1
            if text == original:
                print("no changes")
                return 0
            try:
                value = yaml.safe_load(text)
                if value is None:
                    raise ValueError("the workflow is empty: write a preset name or a list of stages")
                wf, errors = _workflow_problems(value)
                if errors:
                    raise ValueError("invalid workflow: " + "; ".join(errors))
                return _workflow_apply(args, name, value, wf)
            except yaml.YAMLError as e:
                problem = f"not valid YAML: {e}"
            except ValueError as e:
                problem = str(e)
            print(f"koi: {problem}", file=sys.stderr)
            if not (prompt.interactive(args) and prompt.confirm("Edit again?", True)):
                print("nothing was changed", file=sys.stderr)
                return 1
    except ValueError as e:  # the project file itself (read or write)
        print(f"koi: {e}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def cmd_workflow(args) -> int:
    if args.action is None:
        cli._missing("workflow", "action")
    if args.action == "preset":
        if not args.arg:
            cli._missing("workflow", f"NAME (one of {', '.join(w.PRESETS)})")
        return cmd_workflow_preset(args)
    if args.arg:
        cli._SUBS["workflow"].error(f"{args.action} takes no NAME")
    if args.from_file and args.action != "set":
        cli._SUBS["workflow"].error("--from goes with set: koi workflow set --from FILE")
    if args.dry_run and args.action not in ("set", "preset"):
        cli._SUBS["workflow"].error("--dry-run goes with set and preset")
    if args.yaml and args.action != "show":
        cli._SUBS["workflow"].error("--yaml goes with show: koi workflow show --yaml")
    if getattr(args, "stage", None) or getattr(args, "tool", None):
        if args.action != "edit" or not (args.stage and args.tool):
            cli._SUBS["workflow"].error("--stage and --tool go together, with edit: koi workflow edit --stage ID --tool NAME")
        return cmd_workflow_stage_tool(args)
    if args.action == "show":
        return cmd_workflow_yaml(args) if args.yaml else cmd_workflow_show(args)
    if args.action == "set":
        return cmd_workflow_set(args)
    return cmd_workflow_edit(args)


def cmd_mcp(args) -> int:
    from koi import mcp_cli

    return mcp_cli.run(args)


def cmd_skills(args) -> int:
    from koi import skills_cli

    return skills_cli.run(args)
