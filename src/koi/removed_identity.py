"""What `git.commit_identity`, a setting koi no longer has, means for `git.co_author` (pure; temporary, like
`removed_settings.py`, its only caller).

`commit_identity: off` is now `co_author: off`, and a project's own choice counted more than the machine-wide one. So a
project file cannot be moved alone: koi.yaml, as it was before its own keys went, says what the project overrode."""

from __future__ import annotations

import json
from typing import Any

from koi import coauthor

OLD, NEW = "commit_identity", "co_author"
KEEP = object()  # `co_author` stays as the file has it


def _show(value: Any) -> str:
    return json.dumps(coauthor.OFF if value is False else value, ensure_ascii=False, default=str)


def move(own: Any, above: Any, at: str = "git.") -> tuple[Any, str] | None:
    """(the file's new `co_author` or KEEP, what to tell the person), None when nothing moves. `own`: the `git` section
    of the file; `above`: the machine-wide one, for a project file; `at`: where the section is, for the text."""
    own, above = (x if isinstance(x, dict) else {} for x in (own, above))
    name, above_off = own.get(NEW), coauthor.is_off(above.get(OLD))
    if OLD not in own:
        if above_off and NEW in own and not coauthor.is_off(name):  # this name never counted: it must not start to
            return coauthor.OFF, f'{at}{NEW} was {_show(name)}, now "off" as the machine-wide git.{OLD} was'
        return None
    was = f"{at}{OLD} was {_show(own[OLD])}, now "
    if coauthor.is_off(own[OLD]):
        if coauthor.is_off(name):
            return KEEP, ""
        return coauthor.OFF, f'{was}{at}{NEW} is "off"' + (f" (it was {_show(name)})" if name else "")
    if coauthor.is_off(name):
        return KEEP, f"{was}{at}{NEW}: off decides alone: koi is the author, nobody is credited"
    lost = "" if own[OLD] in ("human-author", None) else f"{was}who asked for a ticket is the author and koi the co-author"
    if NEW in own or not (above_off or coauthor.is_off(above.get(NEW))):
        return KEEP, lost
    # the project had people as authors although the machine has not: say so in the project
    value = above.get(NEW) if coauthor.parse(above.get(NEW)) else None
    return value, lost or f"{was}{at}{NEW} is {_show(value)}: people stay the authors here"
