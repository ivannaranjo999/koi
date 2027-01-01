"""Command handlers of the thing `project-tool`: koi get, describe, set and delete project-tool.

"Tool" alone means the AI tool (`koi set tool`), so every text here says "project tool".
"""
from __future__ import annotations

import sys

from koi import cli, project_tools, settings, textfmt
from koi.commands import pairs
from koi.things import output

BUILD = ("A project tool is not in the agents' image before your yes: koi describe todo PROJECT-TOOLS shows the steps, "
         "koi approve PROJECT-TOOLS lets koi build them (or: koi run image --for-project).")
KEYS = ("install", "check", "note", "files", "secrets")
LISTS = ("install", "files", "secrets")


def _unknown(name: str) -> int:
    print(f"koi: no project tool {name!r} (see `koi get project-tools`)", file=sys.stderr)
    return 1


def _find(tools: list, name: str):
    return next((t for t in tools if t.name == name), None)


def get_project_tools(args) -> int:
    tools = cli._cfg(args).project_tools
    if args.name:
        tools = [t for t in tools if t.name == args.name]
        if not tools:
            return _unknown(args.name)
    if args.output:
        rows = [t.data() for t in tools]
        output.show(args.output, rows[0] if args.name else rows, ident=lambda r: r["name"])
        return 0
    if not tools:
        return textfmt.empty("no project tools declared (add one: koi set project-tool NAME install=... check=...)")
    print(textfmt.table(["NAME", "CHECK", "NOTE"], [[t.name, t.check, t.note] for t in tools], right=[]))
    print(BUILD)
    return 0


def describe_project_tool(args) -> int:
    tool = _find(cli._cfg(args).project_tools, args.name)
    if tool is None:
        return _unknown(args.name)
    print(f"Project tool {tool.name}")
    print("Install lines (run as root when the image is built):")
    print("\n".join(f"  {line}" for line in tool.install))
    print(f"Check: {tool.check}")
    if tool.files:
        print(f"Files, in {project_tools.FILES_AT} for the install lines: {', '.join(tool.files)}")
    if tool.secrets:
        print(f"Secrets, in {project_tools.SECRETS_AT}/NAME for the install lines: {', '.join(tool.secrets)}")
    print(f"Note for agents: {tool.note or 'none'}")
    print(BUILD)
    return 0


def _save(project: str, tools: list) -> None:
    """Check the whole list, then write the project file once (a backup is kept; ValueError writes nothing)."""
    rows = [t.data() for t in project_tools.parse([t.data() for t in tools])]
    if rows:
        text = settings.block_text("project", project, project_tools.KEY, rows)
    else:
        text = settings.removed_text("project", project, project_tools.KEY)
    settings.check_text("project", project, text)
    settings.write_file("project", project, text)


def set_project_tool(args) -> int:
    cfg = cli._cfg(args)
    new = pairs.parse(args.pairs, KEYS, cli._SUBS["set project-tool"].error, may_be_empty=("note", "files", "secrets"),
                      as_typed=KEYS, repeated=LISTS)
    if not new:
        cli._SUBS["set project-tool"].error(f"say what to set: {', '.join(f'{k}=...' for k in KEYS)}")
    old = _find(cfg.project_tools, args.name)
    if old is None and not ("install" in new and "check" in new):
        print(f"koi: a new project tool needs install=... and check=... ({args.name!r} is not declared yet)", file=sys.stderr)
        return 1
    try:
        new |= {k: [v for v in new[k] if v] for k in LISTS if k in new}  # `files=` alone: none any more
        row = {**(old.data() if old else {"name": args.name}), **new}
        [tool] = project_tools.parse([row])
        if tool == old:
            print("unchanged")
            return 0
        tools = [tool if t.name == args.name else t for t in cfg.project_tools]
        _save(cfg.name, tools if old else [*tools, tool])
    except (ValueError, OSError) as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    print(f"{'changed' if old else 'declared'} the project tool {tool.name}. {BUILD}")
    return 0


def delete_project_tool(args) -> int:
    cfg = cli._cfg(args)
    if _find(cfg.project_tools, args.name) is None:
        return _unknown(args.name)
    try:
        _save(cfg.name, [t for t in cfg.project_tools if t.name != args.name])
    except (ValueError, OSError) as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    print(f"removed the project tool {args.name}. If it was built into the project's image, it stays there until you run: "
          "koi run image --for-project")
    return 0
