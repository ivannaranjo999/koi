"""`koi mcp assign`: set a stage's MCP servers (split from mcp_cli.py). Helpers of `mcp_cli` are called as `mcp_cli._x`."""
from __future__ import annotations

import copy
import dataclasses

from koi import cli_scope, config as config_mod, prompt, settings, workflow as w, yamledit

_STAGE_DEFAULTS = {f.name: f.default for f in dataclasses.fields(w.Stage) if f.default is not dataclasses.MISSING}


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
    from koi import mcp_cli
    from koi.commands import config_cmd

    pname = getattr(args, "project", None)
    if not pname:
        try:
            pname = config_cmd._project_name(args)
        except Exception:
            raise cli_scope.fail("koi mcp assign STAGE [SERVER ...]: needs a project (-p NAME or run inside its repo): "
                        "stages belong to the project's workflow")
    elif not config_mod.exists(pname):
        raise cli_scope.fail(f"no project named {pname!r} (run `koi init`)")
    if not args.names:
        raise cli_scope.fail("koi mcp assign: missing STAGE (usage: koi mcp assign STAGE [SERVER ...]; no server clears the stage)")
    stage_id, wanted = args.names[0], list(dict.fromkeys(args.names[1:]))
    wf, raw = mcp_cli._workflow(pname)
    if stage_id not in wf.ids:
        raise cli_scope.fail(f"unknown stage {stage_id!r} in project {pname} (stages: {', '.join(wf.ids)})")
    eff = mcp_cli._effective(pname)
    unknown = [n for n in wanted if n not in eff]
    if unknown:
        raise cli_scope.fail(f"unknown server(s): {', '.join(unknown)} (see `koi mcp list`)")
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
            raise cli_scope.fail(f"{n} is marked writes_outside_repo: it may change things outside the repository, so a "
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
        cur = list(mcp_cli._own("project", pname).get(n, {}).get("approved_stages") or eff[n].get("approved_stages") or [])
        text = yamledit.set_value(text, ["mcp", "servers", n, "approved_stages"], [*cur, stage_id])
    try:
        text = settings.block_text("project", pname, "workflow", stages, text=text)
        settings.check_text("project", pname, text)
    except ValueError as e:
        raise cli_scope.fail(str(e))
    for n in need:
        print(f"approved {n} for stage {stage_id} in project {pname}")
    target = settings.file_for("project", pname)
    if text == target.read_text():
        print("unchanged (already that assignment)")
        return 0
    config_cmd._changed(settings.write_file("project", pname, text), None, "project")
    return 0
