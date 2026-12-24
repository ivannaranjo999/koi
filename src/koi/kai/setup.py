"""Setup mode of kAI: what `koi init` and the dashboard tell a new chat about the project they just made. No Docker
here."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from koi import paths

PROMPT = Path(__file__).resolve().parent / "setup_prompt.md"
REPO_PART = PROMPT.with_name("setup_repo.md")  # what to build: for a repository of the human
IDEA_PART = PROMPT.with_name("setup_idea.md")  # the same for a project koi made from an idea
MAX_IDEA = 1500  # characters: tmux refuses commands over 16 KB, and the ticket has the whole text
# Files that say nothing about how to build or test: a repository with only these is still empty.
NOT_CODE = (".git", ".gitattributes", ".gitignore", ".ds_store")
NOT_CODE_STEMS = ("readme", "license", "licence")


def is_empty(repo: Path) -> bool:
    return all(p.name.lower() in NOT_CODE or p.name.lower().split(".")[0] in NOT_CODE_STEMS for p in repo.iterdir())


def has_commits(repo: Path) -> bool:
    return subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"], cwd=repo, capture_output=True).returncode == 0


def _data(text: object) -> str:
    """Text of a person as a quoted one-line string: a folder name or an idea can hold line breaks that would read as
    instructions."""
    quoted = json.dumps(str(text), ensure_ascii=False)
    return re.sub("[\x7f-\x9f\u2028\u2029]", lambda m: f"\\u{ord(m[0]):04x}", quoted)  # breaks JSON leaves as they are


def _fill(text: str, values: dict[str, str]) -> str:
    """In one pass, so nothing inside a value is replaced."""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m[1]], text)


def _prompt(name: str, repo: Path, began: str, facts: list[str], part: Path, **values: str) -> str:
    text = _fill(PROMPT.read_text(), {"began": began, "build": part.read_text().rstrip(),
                                      **{k: "{{" + k + "}}" for k in ("facts", "name", "env", "path")}})
    return _fill(text, {"facts": "\n".join(f"- {f}" for f in facts), "name": name,
                        "env": _data(paths.project_env(name)), "path": _data(repo), **values})


def opening_prompt(name: str, repo: Path, data_paths: int = 0, committed: bool = True) -> str:
    """`name` is a checked project name. `committed`: the repository had commits before koi's own first one."""
    empty = is_empty(repo)
    facts = ["The repository is empty: there is no code yet." if empty else "The repository has files."]
    if not empty and not committed:
        facts.append("Its files are not committed yet, and agents only see committed files: ask the human to commit them.")
    if data_paths:
        facts.append(f"koi found data the project seems to use ({data_paths} path{'s' if data_paths > 1 else ''}): "
                     "handle the open item \"Choose data for agents\" in the Data step.")
    return _prompt(name, repo, "the human just ran `koi init`", facts, REPO_PART)


def idea_prompt(name: str, repo: Path, idea: str, ticket: str) -> str:
    """The same for a project koi just made from `idea`, which is already filed as `ticket`."""
    said = idea if len(idea) <= MAX_IDEA else idea[:MAX_IDEA] + "… (cut: the ticket has the whole text)"
    return _prompt(name, repo, "the human just created this project in the dashboard",
                   ["koi just made the repository: there was no code yet, only a README and a changelog."],
                   IDEA_PART, idea=_data(said), ticket=ticket)
