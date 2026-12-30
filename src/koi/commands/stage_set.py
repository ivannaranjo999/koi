"""`koi set workflow --stage ID tool=NAME mcp=A,B`: keys of one stage, without an editor."""
from __future__ import annotations

from koi import cli_scope, mcp_cli, prompt, settings, workflow as w, yamledit
from koi.commands import pairs, workflow_cmd

KEYS = {"tool": "the agent tool of the stage (claude, codex, copilot, gemini, ...); default = the project's tool",
        "mcp": "A,B: the MCP servers it may use, instead of the ones it has (empty: none)"}


def _check_tool(tool: str) -> None:
    from koi import executors

    known = [n for n in executors.names() if n != "human"]
    if tool != "default" and tool not in known:
        raise cli_scope.fail(f"unknown tool {tool!r} (use {', '.join(known)}, or default)")


def _unapproved(args, name: str, stage_id: str, wanted: list[str]) -> list[str]:
    """The servers that write outside the repository and that a person allows in this stage just now. Without that yes
    the command ends and nothing changes; a dry run only names them."""
    known = mcp_cli._effective(name)
    if unknown := [n for n in wanted if n not in known]:
        raise cli_scope.fail(f"unknown server(s): {', '.join(unknown)} (see `koi get mcp`)")
    need = [n for n in wanted if known[n].get("writes_outside_repo") and stage_id not in (known[n].get("approved_stages") or [])]
    for n in need:
        if args.dry_run:
            print(f"{n} can write outside the repository: saving this needs a person's yes for stage {stage_id}")
        elif not (args.approve or (prompt.interactive(args) and prompt.confirm(
                f"{n} can write outside the repository. Allow it in stage {stage_id!r} of {name}?", False))):
            raise cli_scope.fail(
                f"{n} is marked writes_outside_repo: it may change things outside the repository, so a person must approve "
                f"each stage. Run `koi set workflow --stage {stage_id} mcp={','.join(wanted)} -p {name}` in a terminal and "
                "answer y, or pass --approve. Nothing was changed.")
    return need


def _approve(text: str, name: str, stage_id: str, servers: list[str]) -> str:
    """The project file with the approvals: at project level, merged over a machine-wide definition."""
    known, own = mcp_cli._effective(name), mcp_cli._own("project", name)
    for n in servers:
        stages = own.get(n, {}).get("approved_stages") or known[n].get("approved_stages") or []
        text = yamledit.set_value(text, ["mcp", "servers", n, "approved_stages"], [*stages, stage_id])
    return text


def set_stage(args, name: str, stage_id: str, new: dict[str, str]) -> int:
    """Everything is checked first, then written in one step. A preset is written out as its list of stages."""
    try:
        wf, raw = mcp_cli._workflow(name)
    except ValueError as e:
        raise cli_scope.fail(f"the current workflow is invalid: {e}")
    if stage_id not in wf.ids:
        raise cli_scope.fail(f"no stage {stage_id!r} in project {name} (stages: {', '.join(wf.ids)})")
    stages = w.stage_list(wf, raw)
    stage = next(s for s in stages if str(s["id"]) == stage_id)
    before, approved = dict(stage), []
    if "tool" in new:
        _check_tool(new["tool"])
        stage.pop("tool", None)
        if new["tool"] != "default":
            stage["tool"] = new["tool"]
    if "mcp" in new:
        wanted = pairs.names(new["mcp"])
        approved = _unapproved(args, name, stage_id, wanted)
        old = {(i if isinstance(i, str) else i["server"]): i for i in (stage.pop("mcp", None) or [])}
        if wanted:
            stage["mcp"] = [old.get(n, n) for n in wanted]  # an entry may have more keys than its name
    if stage == before and not approved:
        print(f"unchanged (stage {stage_id} has that already)")
        return 0
    try:
        wf_new, errors = workflow_cmd._workflow_problems(stages)
        if errors:
            raise ValueError("invalid workflow: " + "; ".join(errors))
        return workflow_cmd._workflow_apply(args, name, stages, wf_new, _approve(settings._read("project", name), name, stage_id, approved),
                                            [f"approved {n} for stage {stage_id} in project {name}" for n in approved])
    except ValueError as e:
        raise cli_scope.fail(str(e))
