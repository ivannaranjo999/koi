"""Setup mode of kAI: what `koi init` tells a new chat about the project it just registered. No Docker here."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from koi import paths

PROMPT = Path(__file__).resolve().parent / "setup_prompt.md"
# Files that say nothing about how to build or test: a repository with only these is still empty.
NOT_CODE = (".git", ".gitattributes", ".gitignore", ".ds_store")
NOT_CODE_STEMS = ("readme", "license", "licence")


def is_empty(repo: Path) -> bool:
    return all(p.name.lower() in NOT_CODE or p.name.lower().split(".")[0] in NOT_CODE_STEMS for p in repo.iterdir())


def has_commits(repo: Path) -> bool:
    return subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"], cwd=repo, capture_output=True).returncode == 0


def _data(text: object) -> str:
    """A path as a quoted one-line string: a folder name can hold line breaks that would read as instructions."""
    return json.dumps(str(text), ensure_ascii=False)


def opening_prompt(name: str, repo: Path, data_paths: int = 0, committed: bool = True) -> str:
    """`name` is a checked project name. `committed`: the repository had commits before koi's own first one."""
    empty = is_empty(repo)
    facts = ["The repository is empty: there is no code yet." if empty else "The repository has files."]
    if not empty and not committed:
        facts.append("Its files are not committed yet, and agents only see committed files: ask the human to commit them.")
    if data_paths:
        facts.append(f"koi found data the project seems to use ({data_paths} path{'s' if data_paths > 1 else ''}): "
                     "handle the open item \"Choose data for agents\" in the Data step.")
    text = PROMPT.read_text()
    # the paths go in last: nothing in them is replaced
    for key, value in (("facts", "\n".join(f"- {f}" for f in facts)), ("name", name),
                       ("env", _data(paths.project_env(name))), ("path", _data(repo))):
        text = text.replace("{{" + key + "}}", value)
    return text
