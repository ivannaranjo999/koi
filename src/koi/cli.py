"""The `koi` command."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from koi import config as config_mod, paths, prompt
from koi.board import Board
from koi.broken_tickets import BrokenTicketError
from koi.dropped import StillDropped
from koi.project_tools import BadProjectTools
from koi.commands import init_cmd
from koi.commands.cli_help import command_names, commands_hint
from koi.commands.parser import _build_parser, _hint_for

_SUBS: dict = {}  # subcommand name -> its parser (so a missing argument gives today's usage error)
HINT = "Run without arguments in a terminal to be asked for them (see --no-input)."


def _missing(name: str, what: str) -> None:
    """Fail exactly like argparse does for a required argument (usage text, exit code 2)."""
    _SUBS[name].error(f"the following arguments are required: {what}")


def _cfg(args) -> config_mod.Config:
    return config_mod.find_project(getattr(args, "project", None))


def _pid_alive() -> int | None:
    """The supervisor's pid (one `koi up` for all projects), if it is running."""
    from koi.kai import inside

    if inside.inside():  # a pid of the host means nothing in kAI's container
        return inside.supervisor_pid()
    from koi.supervisor import pid_path

    try:
        pid = int(pid_path().read_text().strip())
        if pid == os.getpid():  # after a self-update koi exec()s itself and keeps its pid
            return None
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- commands
def _add_project(args, repo_arg: str | None, kai: bool = False) -> Path | None:
    """Shared by `koi init` and `koi create project --repo`: ask (in a terminal), create, check, print NEXT STEPS.
    `kai`: kAI does the setup afterwards, so ask nothing and leave the check and NEXT STEPS out."""
    from koi import first_tool, project_kind, projects, toolchains, wizard

    repo = Path(repo_arg or ".").expanduser().resolve()
    name, auto_merge, verify, branch, runner = args.name, args.auto_merge, args.verify, args.branch, args.runner
    interactive = prompt.interactive(args) and not args.yes and not kai
    if not (repo / ".git").exists():
        print(f"koi: {repo} is not a git repository", file=sys.stderr)
        if args.cmd == "init":
            init_cmd.explain_no_git(repo)
        return None
    from koi import detect

    found = detect.detect(repo)
    changes = project_kind.choose(repo, args.changes)
    existing = changes == project_kind.SMALL
    if existing:
        found.base_branch, found.work_branch = detect.own_branches(repo)
    print("Detected:")
    print("\n".join("  " + ln for ln in detect.summary_lines(found)))
    if not found.docker:
        print(detect.LOCAL_NOTE)
    try:
        tool, local = first_tool.resolve(args, interactive)
    except ValueError as e:
        print(f"koi: {e}", file=sys.stderr)
        return None
    if branch is None:
        branch = existing and found.work_branch or found.base_branch
    if verify is None and not interactive:
        verify = found.verify_command
    if interactive:
        print("A few quick questions (Enter accepts the answer in brackets).")
        if name is None:
            while True:
                name = wizard.ask("Project name", repo.name)
                try:
                    projects.check_name(name)
                    break
                except projects.ProjectError as e:
                    print(f"  {e}")
        if not auto_merge:
            auto_merge = wizard.ask_yes_no("Merge by itself after review and tests?", False)
        if verify is None:
            guess = found.verify_command or ""
            verify = wizard.ask("Test command to verify merges (empty = none)", guess) or None
        if args.branch is None:
            branch = wizard.ask("Branch your project works on (tickets start from it and go back to it)" if existing
                                else "Release branch (work happens on a separate dev branch)", branch)
        if runner is None:
            while True:
                runner = wizard.ask("Runner: docker (isolated) or local", found.runner)
                if runner in ("docker", "local"):
                    break
                print("  please answer docker or local")
    own = {"work_branch": found.work_branch} if found.work_branch else {}
    if existing:
        own["work_branch"], branch = project_kind.branches(branch, found.base_branch, found.work_branch)
    try:
        pdir = projects.init_project(repo, name, args.billing, runner or found.runner, auto_merge, verify, branch,
                                     tool=tool, local=local, changes=changes, **own)
    except projects.ProjectError as e:
        print(f"koi: {e}", file=sys.stderr)
        if args.cmd == "init" and isinstance(e, projects.ProjectExists):
            print(init_cmd.CHANGE_IT, file=sys.stderr)
        return None
    print(f"\nCreated koi project {pdir.name!r}\n  config: {paths.project_config(pdir.name)}\n"
          f"  secrets: {paths.secrets_env()} (shared), {paths.project_env(pdir.name)} (this project)\n"
          f"  board: {pdir / 'board'}\n  AI tool: {tool}")
    cfg = config_mod.load(pdir.name, with_secrets=False)
    if changes or project_kind.small(cfg):  # small may also come from the machine-wide level
        print(f"\n{project_kind.sentence(cfg)}\n  {project_kind.change_hint(cfg)}")
        if project_kind.small(cfg):
            print(f"{project_kind.ways(cfg)}\n  {project_kind.ways_hint(cfg)}")
    if project_kind.uncommitted(repo):
        print(f"\n{project_kind.NOT_COMMITTED}")
    if kai and (found := toolchains.report(cfg.repo, cfg.runner.kind, cfg.runner.image)):  # else `koi doctor` says it
        print(f"\nThe project {found.sentence}" + (f"\n  {found.hint}" if found.hint else ""))
    if not kai:
        wizard.report(pdir, bool(_pid_alive()))
    return pdir


def _stores(cfg):
    from koi.store import Store

    return Store(cfg.db_path), Board.for_config(cfg)


def _cfg_ask(args) -> config_mod.Config:
    """Like _cfg, but in a terminal with several projects and no clue which one, let the user pick."""
    if prompt.interactive(args) and not args.project and not os.environ.get("KOI_PROJECT"):
        rows = config_mod.projects()
        if len(rows) > 1:
            try:
                return config_mod.find_project(None)
            except SystemExit:
                cfgs = [config_mod.load(r) for r in rows]
                i = prompt.choose("Which project?", [f"{c.name}  ({c.repo})" for c in cfgs])
                return cfgs[i]
    return _cfg(args)


def _pick_ticket(args, board: Board, name: str, skip=(), first=()) -> str | None:
    """The ticket id from args, or (in a terminal) one picked from a list. None = nothing to pick."""
    if args.id:
        return args.id
    if not prompt.interactive(args):
        _missing(name, "id")
    ts = [t for t in board.tickets() if t.status not in skip]
    ts.sort(key=lambda t: (t.status not in first, t.number))
    if not ts:
        print("no tickets to pick from")
        return None
    i = prompt.choose("Which ticket?", [f"{t.id}  {t.status:<12} {t.title}" for t in ts])
    return ts[i].id


# What each choice of a positional argument means, shown after a usage error. Keyed by command, then
# argument dest, then choice. tests/test_cli_errors.py fails when a choice here is missing.
CHOICE_HELP: dict[str, dict[str, dict[str, str]]] = {
    "cost": {"period": {
        "today": "since local midnight",
        "week": "the last 7 days",
        "month": "since the 1st of this month, local midnight",
        "all": "since the first run of the project (default)",
    }},
}


def choice_help(cmd: str, dest: str, choice: str) -> str:
    """One line about a choice of `koi CMD`'s argument DEST ('' when there is none)."""
    return CHOICE_HELP.get(cmd, {}).get(dest, {}).get(choice, "")


class _KoiParser(argparse.ArgumentParser):
    """argparse whose usage errors also say what can be done: the commands, or the choices of an argument."""

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        # Python 3.14+: "maybe you meant 'status'?" for a typo (ignored before); `error` does it for the commands
        self.suggest_on_error = self.prog != "koi"

    def error(self, message: str) -> None:
        if self.prog == "koi" and "invalid choice" in message:
            # not argparse's flat list, which also has the internal `smoke`: name the bad command, then the commands
            message = message.split(" (choose from")[0]
            from koi.things.table import nearest

            if guess := nearest(message.rsplit("invalid choice: ", 1)[1].strip("'\""), command_names()):
                message += f", did you mean: koi {guess}"
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\n{self._what_to_do()}")

    def _what_to_do(self) -> str:
        if self.prog == "koi":  # the top-level parser: list the commands
            return commands_hint()
        cmd = self.prog.split()[-1]
        lines = []
        for a in self._actions:
            if a.option_strings or not a.choices or isinstance(a, argparse._SubParsersAction):
                continue
            width = max(len(str(c)) for c in a.choices)
            lines.append(f"{a.dest} is one of:")
            lines += [f"  {c:<{width}}  {choice_help(cmd, a.dest, c)}".rstrip() for c in a.choices]
        lines.append(f"More: {self.prog} -h")
        return "\n".join(lines) + "\n"


def parse(argv: list[str]) -> argparse.Namespace:
    """What a person typed, parsed. SystemExit with the usage error when it makes no sense."""
    from koi.things.parse import rewrite

    parser = _build_parser()
    return parser.parse_args(rewrite(argv, parser, _SUBS))


def main(argv: list[str] | None = None) -> int:
    typed = sys.argv[1:] if argv is None else argv
    args = parse(typed)
    from koi import home_layout, removed_settings
    from koi.kai import inside

    in_kai = inside.inside()
    why = inside.refusal(args, typed) if in_kai else None
    if why:
        print(f"koi: {why}", file=sys.stderr)
        return 1
    # these commands leave ~/.koi as it is: `smoke` is read-only, `doctor` only reports, `run ci-check` is a merge check
    if not in_kai and args.cmd not in ("down", "doctor", "smoke") and getattr(args, "thing", None) != "ci-check":
        home_layout.write_readme()
        removed_settings.clean_files(events=args.cmd == "up")
    try:
        return int(args.fn(args) or 0)
    except BrokenTicketError as e:
        print(f"koi: {e}\nfix: {e.hint}", file=sys.stderr)
        return 1
    except (StillDropped, BadProjectTools) as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        msg = str(e.args[0])
        hint = _hint_for(msg)
        print(f"koi: {msg}" + (f"\n{hint}" if hint else ""), file=sys.stderr)
        return 1
