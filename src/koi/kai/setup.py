"""Setup mode of kAI: what `koi init` and the dashboard tell a new chat about the project they just made. No Docker
here."""
from __future__ import annotations

import json
import re
from pathlib import Path

from koi import paths, project_kind

PROMPT = Path(__file__).resolve().parent / "setup_prompt.md"
REPO_PART = PROMPT.with_name("setup_repo.md")  # what to build: for a repository of the human
IDEA_PART = PROMPT.with_name("setup_idea.md")  # the same for a project koi made from an idea
MAX_IDEA = 1500  # characters: tmux refuses commands over 16 KB, and the ticket has the whole text


def is_empty(repo: Path) -> bool:
    return not any(project_kind.is_code(p.name) for p in repo.iterdir())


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


def opening_prompt(name: str, repo: Path, data_paths: int = 0, small: str = "", ways: str = "",
                   versions: str = "") -> str:
    """`name` is a checked project name. `small` and `ways`: `project_kind.sentence` and `ways` of a project with small
    changes only. `versions`: the sentence of `toolchains.report`."""
    empty = is_empty(repo)
    facts = ["The repository is empty: there is no code yet." if empty else "The repository has files."]
    if project_kind.uncommitted(repo):
        facts.append(f"{project_kind.NOT_COMMITTED} Ask the human to do it.")
    if small:
        facts.append(f"The project is set up as \"{small}\". Propose only how koi works with the code as it is: do not "
                     "propose to modernise, restructure or restyle it, unless the human asks.")
        if ways:
            facts.append(f"koi set how work reaches the project: \"{ways}\". Propose to keep that.")
    if versions:
        facts.append(f"Language versions, as the repository's files give them: the project {versions}.")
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
