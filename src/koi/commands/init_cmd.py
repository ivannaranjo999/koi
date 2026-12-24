"""`koi init`: ask for the AI tool, register the repository, then let kAI set up the rest in a chat or ask questions."""
from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path

from koi import config as config_mod
from koi import data_requests, datadetect, executors, first_tool, paths, projects, prompt, wizard
from koi.commands import chat_cmd, data_init
from koi.kai import container, mounts, setup

CHANGE_IT = "To change its settings by talking, run `koi chat`."


def _error(text: str) -> None:
    print(f"koi: {text}", file=sys.stderr)


# ------------------------------------------------------------------ before registering
def explain_no_git(repo: Path) -> None:
    """After the "not a git repository" error: the command that fixes it."""
    if not repo.is_dir():
        return
    around = next((p for p in repo.parents if (p / ".git").exists()), None)
    if around:
        print(f"If you meant the repository around it: koi init {shlex.quote(str(around))}", file=sys.stderr)
    print(f"To make it one: git -C {shlex.quote(str(repo))} init -b main   (then run `koi init` again)",
          file=sys.stderr)


def _offer_git_init(repo: Path) -> bool:
    """For an empty folder: ask, then `git init`. False only when git itself fails."""
    if not repo.is_dir() or (repo / ".git").exists() or any(repo.iterdir()):
        return True
    if not prompt.confirm(f"{repo} is empty and not a git repository yet. Run `git init` in it?", True):
        return True  # the usual error follows
    try:
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as e:
        _error(f"git init failed: {(getattr(e, 'stderr', None) or str(e)).strip()}")
        return False
    return True


def _registered_as(repo: Path) -> str | None:
    return next((name for name, r in mounts.project_repos()[0] if r.resolve() == repo), None)


def _name_problem(name: str) -> str | None:
    try:
        name = projects.check_name(name)
    except projects.ProjectError as e:
        return str(e)
    return f"a project named {name!r} already exists" if paths.project_config(name).exists() else None


def _choose_name(folder: str) -> str:
    """The folder's name; asks only when koi cannot use it."""
    name, problem = folder, _name_problem(folder)
    while problem:
        print(f"  {problem}")
        name = wizard.ask("Project name")
        problem = _name_problem(name)
    return name


def _claude_credential() -> bool:
    try:
        return container.credential(config_mod.load_global()) is not None
    except (RuntimeError, ValueError, OSError):
        return False


def _why_no_kai(tool: str) -> str | None:
    """kAI runs on Claude: somebody whose project uses another tool gets it only with a Claude credential already set,
    never as a Claude login."""
    if not chat_cmd.in_terminal():
        return "the output is not a terminal"
    if tool != executors.DEFAULT and not _claude_credential():
        return f"it runs on Claude, and this project uses {tool}"
    try:
        container.check_docker()
        container.credential(config_mod.load_global())
    except (RuntimeError, ValueError, OSError) as e:
        return str(e)
    return None


# ------------------------------------------------------------------ with kAI
def _save_data_proposal(cfg) -> int:
    """Store what koi found, so `koi todo show DATA A1` works in the chat before koi ever ran."""
    from koi import cli

    found = datadetect.detect(cfg.repo)
    if found:
        data_requests.save_proposal(cfg, cli._stores(cfg)[0], found)
    return len(found)


def _open_kai(pdir: Path, committed: bool) -> int:
    """The project is registered; whatever goes wrong here, it stays."""
    from koi import cli

    code = 1
    try:
        cfg = config_mod.load(pdir.name)
        text = setup.opening_prompt(cfg.name, cfg.repo, data_paths=_save_data_proposal(cfg), committed=committed)
        print("\nkAI sets up the rest with you.", flush=True)
        chat_cmd.start()
        container.new_window(cfg.name, text)
        code = chat_cmd.connect()
        print("Back to this chat: `koi chat`." + ("" if cli._pid_alive() else " Start koi: `koi up -d`."))
        return code
    except (RuntimeError, ValueError, OSError) as e:
        _error(f"could not open kAI: {e}")
    except KeyboardInterrupt:
        print(file=sys.stderr)
        code = 130
    print(f"\nProject {pdir.name!r} is registered with what koi detected.")
    wizard.report(pdir, bool(cli._pid_alive()))
    print(f"To set up the rest by talking: `koi chat`, then say \"set up {pdir.name}\".")
    return code


def run(args) -> int:
    from koi import cli

    if args.yes or not prompt.interactive(args):
        return data_init.add_project(args, args.repo)
    repo = Path(args.repo or ".").expanduser().resolve()
    known = _registered_as(repo) if args.name is None else None
    if known:
        _error(f"{repo} is already set up as project {known!r}")
        print(CHANGE_IT, file=sys.stderr)
        return 1
    if not _offer_git_init(repo):
        return 1
    if not (repo / ".git").exists():
        return data_init.add_project(args, args.repo)  # prints the error
    try:
        tool, _ = first_tool.resolve(args, True)
    except ValueError as e:
        _error(str(e))
        return 1
    why = _why_no_kai(tool)
    if why:
        print(f"Setting up without kAI: {why}")
        return data_init.add_project(args, args.repo)
    if args.name is None:
        args.name = _choose_name(repo.name)
    committed = setup.has_commits(repo)
    pdir = cli._add_project(args, args.repo, kai=True)
    return _open_kai(pdir, committed) if pdir else 1
