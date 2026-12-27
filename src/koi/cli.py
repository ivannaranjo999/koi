"""The `koi` command."""

from __future__ import annotations

import argparse
import os
import sys
import time  # noqa: F401  (tests patch cli.time.sleep)
from pathlib import Path

from koi import config as config_mod, paths, prompt
from koi.board import STATUSES, Board  # noqa: F401  (tests use cli.STATUSES)
from koi.broken_tickets import BrokenTicketError
from koi.dropped import StillDropped
from koi.commands.daemon import (  # noqa: E402,F401
    cmd_init, cmd_up, cmd_service, _start_dashboard, _stop_dashboard, _stop_kai, cmd_down, _dash_lan_info,
    cmd_dash, _dash_pair, cmd_project, _gate_info, _other_queues, _speed_facts, cmd_status,
)
from koi.commands import init_cmd
from koi.commands.chat_cmd import cmd_chat  # noqa: E402,F401
from koi.commands.first_tool_cmd import cmd_tool  # noqa: F401
from koi.commands.tickets import (  # noqa: E402,F401
    _idea_flow, cmd_goal, cmd_new, cmd_show, cmd_why, cmd_queue, _refused, _stops, cmd_set_status, cmd_retry,
    cmd_move, cmd_pause, cmd_resume, cmd_idea, _ls_rank, _queue_notes, _csv, cmd_ls, _ls_table, cmd_edit,
)
from koi.commands.todo_cmd import cmd_actions  # noqa: F401
from koi.commands.drop_cmd import cmd_drop, cmd_undrop  # noqa: F401
from koi.commands.reports import (  # noqa: E402,F401
    cmd_usage, cmd_cost, _digest_usage, cmd_digest, cmd_issues, _jobs_engine, cmd_jobs, cmd_models,
    cmd_release, cmd_brain, _run_list, cmd_logs,
)
from koi.commands.maintenance import (  # noqa: E402,F401
    cmd_smoke, cmd_doctor, cmd_ci_check, cmd_image, cmd_update, cmd_uninstall,
)

from koi.commands.config_cmd import (  # noqa: E402,F401
    CONFIG_FILES, _FILE_SCOPE, _project_name, _setting_scope, _changed, _secret_input,
    _config_list, _config_edit, _config_menu, cmd_config,
)
from koi.commands.role_cmd import _role_file, _role_set, _role_show, cmd_role  # noqa: E402,F401
from koi.commands.rule_cmd import cmd_rule  # noqa: E402,F401
from koi.commands.workflow_cmd import (  # noqa: E402,F401
    _workflow_problems, _workflow_table, cmd_workflow_show, _workflow_removal, _workflow_apply,
    cmd_workflow_preset, cmd_workflow_stage_tool, cmd_workflow_edit, cmd_workflow, cmd_mcp,
    cmd_skills, cmd_workflow_yaml, cmd_workflow_set, _unknown_roles,
)
from koi.commands.cli_help import (  # noqa: E402,F401
    _verbs, _with_verbs, top_help, commands_hint,
)
from koi.commands.argsets import (  # noqa: E402,F401
    _args_config, _args_models, _args_init, _args_service, _args_show, _args_status, _args_goal, _args_new, _args_why, _args_queue, _args_doctor, _args_actions, _args_todo,
    _args_move, _args_brain, _args_jobs, _args_rule, _args_issues, _args_ci_check, _args_skills, _args_image,
    _args_uninstall, _args_tool, _args_drop, _args_undrop, _args_system_tool, _args_workflow, _args_role, _args_logs,
)
from koi.commands.parser import (  # noqa: E402,F401
    _hint_for, _build_parser,
)

_SUBS: dict = {}  # subcommand name -> its parser (so a missing argument gives today's usage error)
HINT = "Run without arguments in a terminal to be asked for them (see --no-input)."


def _missing(name: str, what: str) -> None:
    """Fail exactly like argparse does for a required argument (usage text, exit code 2)."""
    _SUBS[name].error(f"the following arguments are required: {what}")


def _cfg(args) -> config_mod.Config:
    return config_mod.find_project(getattr(args, "project", None))


def _pid_alive(cfg=None) -> int | None:
    """The supervisor's pid (one `koi up` for all projects), if it is running."""
    from koi.kai import inside

    if inside.inside():  # a pid of the host means nothing in kAI's container
        return inside.supervisor_pid()
    from koi.migrate import old_pid_path
    from koi.supervisor import pid_path

    # old_pid_path: a koi started before the ~/.koi layout migration, so `koi down` can stop it
    for path in (pid_path(), getattr(cfg, "pid_path", None), old_pid_path()):
        if not path:
            continue
        try:
            pid = int(path.read_text().strip())
            if pid == os.getpid():  # after a self-update koi exec()s itself and keeps its pid
                continue
            os.kill(pid, 0)
            return pid
        except (OSError, ValueError):
            continue
    return None


# ---------------------------------------------------------------- commands
def _add_project(args, repo_arg: str | None, kai: bool = False) -> Path | None:
    """Shared by `koi init` and `koi project add`: ask (in a terminal), create, check, print NEXT STEPS.
    `kai`: kAI does the setup afterwards, so ask nothing and leave the check and NEXT STEPS out."""
    from koi import first_tool, projects, wizard

    if repo_arg is None and args.cmd == "project" and prompt.interactive(args) and not args.yes:
        # Without a terminal (or with --yes) the current directory is used, as before.
        here = Path.cwd()
        repo_arg = prompt.ask("Path of the git repository", str(here) if (here / ".git").exists() else "")
        if not repo_arg:
            print("koi: no path given", file=sys.stderr)
            return None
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
        branch = found.base_branch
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
            branch = wizard.ask("Release branch (work happens on a separate dev branch)", branch)
        if runner is None:
            while True:
                runner = wizard.ask("Runner: docker (isolated) or local", found.runner)
                if runner in ("docker", "local"):
                    break
                print("  please answer docker or local")
    try:
        pdir = projects.init_project(repo, name, args.billing, runner or found.runner, auto_merge, verify, branch,
                                     tool=tool, local=local,
                                     **({"work_branch": found.work_branch} if found.work_branch else {}))
    except projects.ProjectError as e:
        print(f"koi: {e}", file=sys.stderr)
        if args.cmd == "init" and isinstance(e, projects.ProjectExists):
            print(init_cmd.CHANGE_IT, file=sys.stderr)
        return None
    print(f"\nCreated koi project {pdir.name!r}\n  config: {paths.project_config(pdir.name)}\n"
          f"  secrets: {paths.secrets_env()} (shared), {paths.project_env(pdir.name)} (this project)\n"
          f"  board: {pdir / 'board'}\n  AI tool: {tool}")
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
    "brain": {"action": {"maintain": "split oversize notes into index + sub-notes, archive old Log/Decisions entries, fix map notes, refresh code outlines, list what needs attention (no AI)"}},
    "issues": {"action": {"sync": "create or update one issue per ticket now, ignoring debounce and backoff"}},
    "jobs": {"action": {"list": "show idle jobs with last and next run",
                        "show": "one routine's details and history: koi job show NAME",
                        "run": "run one now, ignoring its schedule: koi job run NAME"}},
    "actions": {"action": {"list": "show what agents asked you to do (default)",
                           "show": "one item in full: koi todo show DATA A1, or a gate: koi todo show T-12 G1",
                           "resolve": "mark one done, or say OK: koi todo done T-12 A1 (gate: G1)",
                           "answer": 'answer a planner question (Q1; --defaults for all) or send a gate (G1) back: koi todo answer T-12 Q1 "text"',
                           "apply": "write the setting it asks for, then mark it done: koi todo apply T-12 A1"}},
    "service": {"action": {
        "install": "start koi at login (systemd user unit) and start it now",
        "uninstall": "stop and remove the login service",
        "status": "show whether the service is installed and running",
    }},
    "project": {"action": {
        "list": "list the projects koi knows",
        "new": 'create a project from an idea: `koi project new NAME --idea "..."`',
        "add": "add an existing git repository: `koi project add PATH`",
    }},
    "config": {"action": {
        "get": "print a setting (secrets: only `set` or `not set`)",
        "set": "change a setting: `koi config set KEY VALUE` (secrets: --stdin or asked, hidden)",
        "unset": "reset a setting to its default (removes it from the file)",
        "list": "every setting with its value and default (`--group G`)",
        "edit": "open a config file in $VISUAL/$EDITOR, validated before it is saved",
        "path": "where the config files are (or the file of one KEY)",
    }},
    "image": {"action": {"build": "build the agent image (`--tag NAME` picks its name, `--no-browser` skips Chromium and koi-shot, `--tools claude,codex,copilot,gemini` picks the agent CLIs)"}},
    "role": {"action": {
        "list": "every role with its source: built-in, override (a project copy of a built-in), or custom",
        "show": "print the text in use; whether it is built-in or the project's goes to stderr",
        "set": "save a file (or standard input, `--from -`) as the project's text, without an editor; a new name makes a custom role",
        "edit": "copy the built-in to the project (if not yet) and open it in $VISUAL/$EDITOR; a new name makes a custom role",
        "reset": "delete the project's file so the built-in is used again (a custom role needs --yes)",
        "diff": "show how the project's file differs from the built-in",
    }},
    "rule": {"action": {
        "list": "the project's house rules; skipped lines of a hand-edited file are named",
        "add": 'add a rule: koi rule add NAME "TEXT" (at most 20 rules)',
        "edit": 'change the text of a rule: koi rule edit NAME "TEXT"',
        "remove": "delete a rule: koi rule rm NAME",
    }},
    "mcp": {"action": {
        "list": "show the servers, where each is defined, and whether its secrets are set",
        "add": "define a server: koi mcp add NAME --command CMD [--arg A] | --url URL [--secret-env VAR]",
        "edit": "change a server defined at this level: koi mcp edit NAME --url URL ...",
        "remove": "delete a server (refused while a stage uses it)",
        "enable": "let stages use the server again",
        "disable": "keep the definition but leave the server out of every run",
        "import": "copy servers you pick from .mcp.json, ~/.claude.json, ~/.claude/settings.json or ~/.codex/config.toml (added disabled and unassigned)",
        "test": "probe a server (or every enabled one) without any AI call and record the result",
        "status": "show the stored health of each server (no probing)",
        "usage": "MCP calls, errors and estimated token cost per server and tool, plus unused-server hints: koi mcp usage [NAME] [--period today|week|month] [--json]",
        "assign": "set a stage's servers: koi mcp assign STAGE [SERVER ...] -p NAME (none clears it; comments inside the workflow block are lost)",
    }},
    "skills": {"action": {
        "list": "every skill with the roles whose runs get it, recent runs that got and opened it, token cost, size (`--json`; `-p NAME`: one project)",
        "add": "copy a folder with SKILL.md, local or on GitHub, into your skills folder: koi skill add PATH|ADDRESS (GitHub: shows it and asks; `--force` replaces one of the same name)",
        "remove": "delete one of your own skills: koi skill rm NAME (refused while a role or stage still uses it)",
        "assign": "set the skills a role gets: koi skill assign ROLE NAME... [-p NAME] (`--clear` removes the role's list)",
    }},
    "workflow": {
        "action": {
            "show": "print the project's stages and whether the workflow is valid (`--yaml`: the full text for `set`)",
            "set": "replace the workflow with a file: `koi workflow set --from FILE`, - = standard input (`--move-to STAGE` for removed stages)",
            "edit": "open the workflow in $VISUAL/$EDITOR; saved only when valid (`--move-to STAGE` for removed stages)",
            "preset": "switch to a preset: `koi workflow preset NAME` (`--move-to STAGE` for removed stages)",
        },
        "arg": {
            "default": "one builder session, a small diff review, merge (also without a `workflow:` key)",
            "design": "default, and design work waits for your OK before it merges",
            "standard": "planner, programmer, reviewer, tester, merge",
            "solo": "plan, then build: no review or test stages",
            "strict": "standard plus a security review after review",
            "docs-only": "plan, write, review: no test stage",
        },
    },
    "move": {"status": {
        "backlog": "needs a plan (the planner picks it up)",
        "planned": "plan ready, waiting for a programmer",
        "in_progress": "a programmer or uiux is working, or rework after review or tests",
        "review": "waiting for the reviewer",
        "testing": "waiting for the tester",
        "ready_to_merge": "reviewed and tested; you merge the branch",
        "split": "split into children; becomes done when they all are (set by koi)",
        "done": "finished",
        "needs_human": 'an agent needs your answer (`koi why T-3`, then `koi retry T-3 --note "your answer"`)',
        "paused": "set aside until `koi resume T-3` puts it back",
        "dropped": "will not be done; `koi undrop T-3` puts it back (asks for the reason, like `koi drop`)",
    }},
    "cost": {"period": {
        "today": "since midnight (UTC)",
        "week": "the last 7 days",
        "month": "since the 1st of this month (default)",
    }},
}


# A noun group shares the explanations of its older name; short verbs share those of the long ones.
CHOICE_HELP_ALIAS = {"skill": "skills", "job": "jobs", "todo": "actions", "edit": "move"}
_LONG_VERB = {"ls": "list", "rm": "remove", "done": "resolve"}


def choice_help(cmd: str, dest: str, choice: str) -> str:
    """One line about a choice of `koi CMD`'s argument DEST ('' when there is none)."""
    explained = CHOICE_HELP.get(CHOICE_HELP_ALIAS.get(cmd, cmd), {}).get(dest, {})
    return explained.get(choice) or explained.get(_LONG_VERB.get(choice, ""), "")


class _AnyStatus(tuple):
    """`koi move` choices: the default statuses are listed in help, but a project's workflow may add stage ids,
    so argparse accepts any value and `cmd_move` checks it against the project's board."""

    def __contains__(self, item) -> bool:
        return True


class _KoiParser(argparse.ArgumentParser):
    """argparse whose usage errors also say what can be done: the commands, or the choices of an argument."""

    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self.suggest_on_error = True  # Python 3.14+: "maybe you meant 'status'?" for a typo (ignored before)

    def error(self, message: str) -> None:
        if self.prog == "koi" and "invalid choice" in message:
            # never list the hidden aliases: name the bad command, then the grouped command list
            message = message.split(" (choose from")[0]
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\n{self._what_to_do()}")

    def _what_to_do(self) -> str:
        if self.prog == "koi":  # the top-level parser: list the commands
            from koi.commands.cli_help import commands_hint

            return commands_hint()
        subs = next((a for a in self._actions if isinstance(a, argparse._SubParsersAction)), None)
        if subs is not None:  # a group such as `koi system`: list its commands
            helps = {a.dest: a.help or "" for a in subs._choices_actions}
            width = max((len(name) for name in helps), default=0)
            lines = ["commands:"]
            lines += [f"  {name:<{width}}  {helps[name]}".rstrip() for name in subs.choices if name in helps]
            lines.append(f"run `{self.prog} <command> -h` for details")
            return "\n".join(lines) + "\n"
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


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    from koi import migrate
    from koi.kai import inside

    in_kai = inside.inside()
    why = inside.refusal(args, sys.argv[1:] if argv is None else argv) if in_kai else None
    if why:
        print(f"koi: {why}", file=sys.stderr)
        return 1
    # in kAI's container: never migrate, its check for a running koi cannot see the host's processes
    # `down` must be able to stop an old koi that blocks the migration; `doctor` reports leftovers
    # `smoke` is read-only: it must see the data exactly as it is, so it never migrates
    if not in_kai and args.cmd not in ("down", "doctor", "smoke", "ci-check") and migrate.run_once(lambda m: print(f"koi: {m}", file=sys.stderr)):
        return 1
    try:
        return int(args.fn(args) or 0)
    except BrokenTicketError as e:
        print(f"koi: {e}\nfix: {e.hint}", file=sys.stderr)
        return 1
    except StillDropped as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        msg = str(e.args[0])
        hint = _hint_for(msg)
        print(f"koi: {msg}" + (f"\n{hint}" if hint else ""), file=sys.stderr)
        return 1
