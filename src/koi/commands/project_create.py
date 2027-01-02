"""`koi create project`: a new repository for an idea, or an existing repository with --repo."""
from __future__ import annotations

import sys
from pathlib import Path

from koi import cli, config as config_mod, first_tool, projects, prompt
from koi.commands import data_init

KINDS = ("a new idea: koi makes the repository", "a git repository you already have")


def _refuse_options(args) -> None:
    """An option of the other kind of project is a usage error: it would do nothing."""
    if args.repo:
        given, needs = {"--idea": args.idea, "--no-auto-merge": args.no_auto_merge}, "goes without --repo: it is for a new idea"
    else:
        given = {"--auto-merge": args.auto_merge, "--verify": args.verify, "--runner": args.runner, "--branch": args.branch,
                 "--changes": args.changes}
        needs = "needs --repo PATH: it is for a repository you already have"
    if wrong := [option for option, value in given.items() if value]:
        cli._SUBS["create project"].error(f"{wrong[0]} {needs}")


def _ask_path() -> str:
    here = Path.cwd()
    return prompt.ask("Path of the git repository", str(here) if (here / ".git").exists() else "")


def _ask_name() -> str:
    while True:
        name = prompt.ask("Project name")
        try:
            projects.check_name(name)
            return name
        except projects.ProjectError as e:
            print(f"  {e}")


def _restore(args) -> int:
    from koi.commands import project_delete

    given = {"--repo": args.repo, "--idea": args.idea, "--no-auto-merge": args.no_auto_merge, "--auto-merge": args.auto_merge,
             "--verify": args.verify, "--runner": args.runner, "--branch": args.branch, "--changes": args.changes,
             "--tool": getattr(args, "tool", None)}
    if wrong := [option for option, value in given.items() if value]:
        cli._SUBS["create project"].error(f"{wrong[0]} does not go with --restore")
    if not args.name:
        cli._missing("create project", "NAME")
    return project_delete.restore_project(args)


def create_project(args) -> int:
    if args.restore:
        return _restore(args)
    _refuse_options(args)
    if not args.name and not args.repo:
        if not prompt.interactive(args):
            cli._missing("create project", "NAME or --repo PATH")
        if not args.idea and prompt.choose("What is it?", list(KINDS), default=0) == 1:
            args.repo = _ask_path()
            if not args.repo:
                print("koi: no path given", file=sys.stderr)
                return 1
        else:
            args.name = _ask_name()
            if args.idea is None:
                args.idea = prompt.ask_multiline("First idea for the builder (empty = none)") or None
    try:
        if not args.repo:
            return _new(args)
        args.billing = "subscription"  # `koi init` asks for it, here it is a setting
        return data_init.add_project(args, args.repo)
    except projects.ProjectError as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1


def _new(args) -> int:
    from koi import wizard

    projects.check_name(args.name)
    try:
        tool, local = first_tool.resolve(args, prompt.interactive(args) and not args.yes)
    except ValueError as e:
        raise projects.ProjectError(str(e)) from None
    pdir = projects.new_project(args.name, args.idea, auto_merge=not args.no_auto_merge, tool=tool, local=local)
    print(f"created {pdir.name}: repo {config_mod.load(pdir.name).repo}"
          + f"; AI tool {tool}" + ("; idea queued for the builder" if args.idea else ""))
    running = bool(cli._pid_alive())
    wizard.report(pdir, running)
    if running:
        print("the running koi picks it up within a few seconds")
    return 0
