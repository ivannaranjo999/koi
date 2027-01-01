"""Creating and registering projects (used by the CLI and by dashboard requests)."""

from __future__ import annotations

import re
import json
import subprocess
from pathlib import Path

import yaml

from koi import (
    coauthor, config as config_mod, config_template, executors, paths, project_kind, removed_checked, textfile, yamledit,
)
from koi.board import Board

NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class ProjectError(ValueError):
    pass


class ProjectExists(ProjectError):
    pass


def check_name(name: str) -> str:
    name = name.strip().lower().replace(" ", "-")
    if not NAME.match(name):
        raise ProjectError("project names use lowercase letters, digits, '.', '_' or '-' (max 64)")
    return name


UNION_LINE = "CHANGELOG.md merge=union"


def write_union_attribute(repo: Path) -> bool:
    """Make sure .gitattributes merges CHANGELOG.md with the union driver. True if the file changed."""
    path = repo / ".gitattributes"
    text = textfile.read(path) if path.exists() else ""
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "CHANGELOG.md" and "merge=union" in parts[1:]:
            return False
    if text and not text.endswith("\n"):
        text += "\n"
    path.touch()
    textfile.write_like(path, text + UNION_LINE + "\n")
    return True


def ensure_union_changelog(repo: Path) -> bool:
    """Add the union-merge line for CHANGELOG.md and commit only .gitattributes. Never raises."""
    try:
        if not write_union_attribute(repo):
            return False
        git = ["git", "-c", "user.name=koi", "-c", "user.email=koi@localhost"]
        subprocess.run(["git", "add", "--", ".gitattributes"], cwd=repo, check=True, capture_output=True)
        subprocess.run([*git, "commit", "-q", "-m",
                        "koi: merge CHANGELOG.md with the union driver (fewer merge conflicts)",
                        "--", ".gitattributes"], cwd=repo, check=True, capture_output=True)
        return True
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"warning: could not commit .gitattributes ({e}); add `{UNION_LINE}` yourself")
        return False


def _yaml_text(text: str) -> str:
    """`text` as a YAML value: as it is when that reads back the same, else quoted (`: `, ` #`, line breaks)."""
    try:
        if yaml.safe_load(f"x: {text}") == {"x": text}:
            return text
    except yaml.YAMLError:
        pass
    return yaml.safe_dump(text, default_style='"', allow_unicode=True, width=float("inf")).strip()


def _check_tool(tool: str) -> None:
    known = executors.project_names()
    if tool not in known:
        raise ProjectError(f"unknown AI tool {tool!r}; koi knows {', '.join(known)}")


def _with_tool(text: str, tool: str, local: dict | None) -> str:
    """The rendered template with the project's tool, and its commented `local:` example made real for `local`'s keys."""
    if tool != executors.DEFAULT:
        text = yamledit.set_value(text, "tool", tool)
    if local:
        start = text.index("\n# local:") + 1
        end = text.index("\nbilling:", start)
        lines = [ln.removeprefix("# ") for ln in text[start:end].splitlines()]
        keep = [ln for ln in lines if ln.split(":")[0].strip() in ("local", *local)]
        text = text[:start] + "\n".join(keep) + "\n" + text[end:]
        for key, value in local.items():
            text = yamledit.set_value(text, ["local", key], value)
    return text


def init_project(repo: Path, name: str | None = None, billing: str = "subscription", runner: str = "docker",
                 auto_merge: bool = False, verify: str | None = None, base_branch: str = "main",
                 work_branch: str | None = "koi/dev", tool: str = executors.DEFAULT,
                 local: dict | None = None, changes: str | None = None) -> Path:
    """`tool`: the AI tool the project runs on. `local`: values of its `local:` section (tool local-ai).
    `changes`: what `project_kind.choose` answered. Commits only to a repository without commits and files."""
    _check_tool(tool)
    repo = repo.expanduser().resolve()
    if not (repo / ".git").exists():
        raise ProjectError(f"{repo} is not a git repository")
    name = check_name(name or repo.name)
    cfg_path = paths.project_config(name)
    if cfg_path.exists():
        raise ProjectExists(f"project {name!r} already exists at {cfg_path}")
    text = _with_tool(config_template.TEMPLATE.format(
        name=name, repo=_yaml_text(str(repo)), billing=billing, runner=runner, release_branch=base_branch,
        work_branch=work_branch or base_branch,
        auto_merge="true" if auto_merge else "false", verify=json.dumps(verify) if verify else "null"),
        tool, local)
    for key, value in {**project_kind.settings(changes), **project_kind.git_settings(changes)}.items():
        text = yamledit.set_value(text, key, value)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(text)
    removed_checked.add_new(name)
    paths.ensure_secret_file(paths.project_env(name), PROJECT_ENV)
    paths.ensure_secret_file(paths.secrets_env(), SHARED_ENV)
    pdir = paths.project_dir(name)
    Board(pdir / "board").ensure()
    if project_kind.is_blank(repo):
        ensure_union_changelog(repo)  # agents branch from a commit
    return pdir


SHARED_ENV = (
    "# Secrets shared by every koi project on this machine. Keep this file private (mode 600).\n"
    "# A project's own config/projects/<name>.env overrides these; the real environment overrides both.\n"
    "# Tool claude, subscription: run `claude setup-token` and paste the token here.\n"
    "CLAUDE_CODE_OAUTH_TOKEN=\n"
    "# Tool claude, API mode:\nANTHROPIC_API_KEY=\n"
    "# Tool codex: an OpenAI API key (or run `codex login` on this machine and leave this empty).\nOPENAI_API_KEY=\n"
    "# Tool copilot: a fine-grained GitHub token with the permission \"Copilot Requests\".\nCOPILOT_GITHUB_TOKEN=\n"
    "# Tool gemini: a Gemini API key (or run `gemini` once on this machine, choose Login with Google and leave this empty).\n"
    "GEMINI_API_KEY=\n")

PROJECT_ENV = (
    "# Secrets for this project only. They override ../secrets.env (the shared file).\n"
    "# Optional: open pull requests (fine-grained token, this repo only, Contents + Pull requests)\n"
    "# and read the test results of a private repository (Actions + Checks: read).\n"
    "# GITHUB_TOKEN=\n")


def new_project(name: str, idea: str | None = None, root: Path | None = None, kind: str = "feature", **kwargs) -> Path:
    """Create an empty git repository for a brand-new idea and register it with koi."""
    name = check_name(name)
    _check_tool(kwargs.get("tool", executors.DEFAULT))
    root = (root or config_mod.load_global().projects_path).expanduser()
    repo = root / name
    if repo.exists() and any(repo.iterdir()):
        raise ProjectError(f"{repo} already exists and is not empty")
    repo.mkdir(parents=True, exist_ok=True)

    def g(*a):
        subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)

    g("init", "-q", "-b", "main")
    (repo / "README.md").write_text(f"# {name}\n\n{idea or 'A new project built by koi.'}\n")
    write_union_attribute(repo)
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n\n- Project created by koi.\n")
    g("add", "-A")
    subprocess.run(["git", "-c", "user.name=koi", "-c", "user.email=koi@localhost", "commit", "-q", "-m",
                    project_kind.START_SUBJECT], cwd=repo, check=True, capture_output=True)
    kwargs.setdefault("auto_merge", True)
    pdir = init_project(repo, name, **kwargs)
    if idea:
        Board(pdir / "board").create(idea.strip().splitlines()[0][:100], f"## Goal\n{idea.strip()}\n",
                                     status="backlog", priority=2, kind=kind,
                                     **({"requested_by": who} if (who := coauthor.local_identity(repo)) else {}))
    return pdir
