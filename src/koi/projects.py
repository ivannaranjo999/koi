"""Creating and registering projects (used by the CLI and by dashboard requests)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from koi import config as config_mod
from koi.board import Board

NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class ProjectError(ValueError):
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
    text = path.read_text() if path.exists() else ""
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "CHANGELOG.md" and "merge=union" in parts[1:]:
            return False
    if text and not text.endswith("\n"):
        text += "\n"
    path.write_text(text + UNION_LINE + "\n")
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


def init_project(repo: Path, name: str | None = None, billing: str = "subscription", runner: str = "docker",
                 auto_merge: bool = False, verify: str | None = None, base_branch: str = "main",
                 work_branch: str | None = "dev") -> Path:
    repo = repo.expanduser().resolve()
    if not (repo / ".git").exists():
        raise ProjectError(f"{repo} is not a git repository")
    name = check_name(name or repo.name)
    pdir = config_mod.koi_home() / name
    if (pdir / "koi.yaml").exists():
        raise ProjectError(f"project {name!r} already exists at {pdir}")
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "koi.yaml").write_text(config_mod.TEMPLATE.format(
        name=name, repo=repo, billing=billing, runner=runner, release_branch=base_branch,
        work_branch=work_branch or base_branch,
        auto_merge="true" if auto_merge else "false", verify=f'"{verify}"' if verify else "null"))
    env = pdir / ".env"
    if not env.exists():
        env.write_text(
            "# Secrets for koi. Only the ones you need.\n"
            "# Subscription + docker runner: run `claude setup-token` and paste the token here.\n"
            "CLAUDE_CODE_OAUTH_TOKEN=\n"
            "# API mode:\nANTHROPIC_API_KEY=\n"
            "# Optional: open pull requests (fine-grained token, this repo only, Contents + Pull requests).\n"
            "GITHUB_TOKEN=\n"
            "# Optional: Telegram notifications and commands.\nTELEGRAM_BOT_TOKEN=\n")
    env.chmod(0o600)
    _share_credentials(env)
    Board(pdir / "board").ensure()
    ensure_union_changelog(repo)
    return pdir


def _share_credentials(env: Path) -> None:
    """A new project reuses the Claude/Telegram credentials of another project on this machine (same owner)."""
    shared = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN")
    mine = _read_env(env)
    if any(mine.get(k) for k in shared[:2]):
        return
    for other in config_mod.projects():
        values = {k: v for k, v in _read_env(other / ".env").items() if k in shared and v}
        if other / ".env" != env and values:
            lines = []
            for line in env.read_text().splitlines():
                key = line.split("=", 1)[0] if "=" in line and not line.startswith("#") else None
                lines.append(f"{key}={values[key]}" if key in values and not mine.get(key) else line)
            env.write_text("\n".join(lines) + "\n")
            return


def _read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def new_project(name: str, idea: str | None = None, root: Path | None = None, **kwargs) -> Path:
    """Create an empty git repository for a brand-new idea and register it with koi."""
    name = check_name(name)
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
                    "Start project (created by koi)"], cwd=repo, check=True, capture_output=True)
    kwargs.setdefault("auto_merge", True)
    pdir = init_project(repo, name, **kwargs)
    if idea:
        Board(pdir / "board").create(idea.strip().splitlines()[0][:100], f"## Goal\n{idea.strip()}\n",
                                     status="backlog", priority=2)
    return pdir
