"""House rules: a project's short list of cross-cutting rules that every change must follow. No AI.

The list is `projects/<n>/house-rules.md`: one rule per line, `- name: text`. A person may add headings and notes
by hand; those lines are kept on writing and ignored on reading. Every agent run gets the rules as
`ctx/house-rules.md`; the reviewer names the ones a diff breaks (`house_rules` in result.json).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from koi import paths
from koi.filewrite import atomic_write

FILE = "house-rules.md"  # the name in a run's ctx/
MAX_RULES = 20  # every run reads them all
MAX_NAME = 40
MAX_TEXT = 300
_NAME = re.compile(r"[a-z0-9-]+")


class Rule(NamedTuple):
    name: str
    text: str


def _check_name(name: str) -> str:
    if not _NAME.fullmatch(name) or len(name) > MAX_NAME:
        raise ValueError(f"bad rule name {name!r}: use lower case letters, digits and '-', at most {MAX_NAME} characters")
    return name


def _check_text(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValueError("a rule needs a text")
    if len(text.splitlines()) > 1:
        raise ValueError("the text of a rule must be one line")
    if len(text) > MAX_TEXT:
        raise ValueError(f"the text of a rule has at most {MAX_TEXT} characters (this one has {len(text)})")
    return text


def check(name: str, text: str) -> Rule:
    """A rule within the limits, or ValueError."""
    return Rule(_check_name(name), _check_text(text))


def _split(line: str) -> tuple[str, str] | None:
    """(name, text) of a line meant as a rule (`- ...`), unchecked; None for any other line."""
    if not line.startswith("- "):
        return None
    name, _, text = line[2:].partition(":")
    return name.strip(), text.strip()


def _parse(content: str) -> tuple[list[Rule], list[str]]:
    rules: list[Rule] = []
    problems: list[str] = []
    for number, line in enumerate(content.split("\n"), 1):
        parts = _split(line)
        if parts is None:
            continue
        try:
            rule = check(*parts)
            if any(r.name == rule.name for r in rules):
                raise ValueError(f"the rule {rule.name} is there twice")
            if len(rules) >= MAX_RULES:
                raise ValueError(f"more than {MAX_RULES} rules")
            rules.append(rule)
        except ValueError as e:
            problems.append(f"line {number} skipped: {e}")
    return rules, problems


def load(cfg) -> tuple[list[Rule], list[str]]:
    """The project's rules, and what is wrong with the lines (or the file) that were skipped. Never raises."""
    try:
        return _parse(paths.house_rules(cfg.name).read_bytes().decode(errors="replace"))
    except FileNotFoundError:
        return [], []
    except OSError as e:
        return [], [f"cannot read the house rules: {e}"]


def _lines(cfg) -> list[str]:
    try:
        return paths.house_rules(cfg.name).read_bytes().decode().split("\n")
    except FileNotFoundError:
        return []
    except UnicodeDecodeError:  # writing it back would damage it
        raise ValueError(f"{paths.house_rules(cfg.name)} is not UTF-8 text; fix it by hand first") from None


def _write(cfg, lines: list[str]) -> None:
    atomic_write(paths.house_rules(cfg.name), "\n".join(lines).rstrip("\n") + "\n")


def _at(lines: list[str], name: str) -> list[int]:
    """The lines of the rule `name`, also those a person wrote with a bad text (so they can be edited or removed)."""
    return [i for i, line in enumerate(lines) if (parts := _split(line)) and parts[0] == name]


def unknown(name: str) -> str:
    return f"no rule {name!r} (see `koi get rules`)"


def _existing(lines: list[str], name: str) -> list[int]:
    at = _at(lines, name)
    if not at:
        raise ValueError(unknown(name))
    return at


def add(cfg, name: str, text: str) -> None:
    name, text = check(name, text)
    lines = _lines(cfg)
    if _at(lines, name):
        raise ValueError(f"the rule {name} exists already; change it with `koi set rule {name} TEXT`")
    if len(_parse("\n".join(lines))[0]) >= MAX_RULES:
        raise ValueError(f"a project has at most {MAX_RULES} rules, because every agent run reads them all; "
                         "remove one first (`koi delete rule NAME`)")
    while lines and not lines[-1].strip():
        lines.pop()
    _write(cfg, [*lines, f"- {name}: {text}"])


def edit(cfg, name: str, text: str) -> None:
    text, lines = _check_text(text), _lines(cfg)
    lines[_existing(lines, name)[0]] = f"- {name}: {text}"
    _write(cfg, lines)


def remove(cfg, name: str) -> None:
    lines = _lines(cfg)
    gone = set(_existing(lines, name))
    _write(cfg, [line for i, line in enumerate(lines) if i not in gone])


def context(rules: list[Rule]) -> str:
    """The text of `ctx/house-rules.md`."""
    return ("# House rules of this project\n\nEvery change must follow these rules. Refer to a rule by its name.\n\n"
            + "".join(f"- {r.name}: {r.text}\n" for r in rules))


def for_run(cfg, ctx: Path, event: Callable[[str, str], Any]) -> bool:
    """Write the rules into a run's ctx folder; False when there are none. A problem is an event, never a failed run."""
    try:
        rules, problems = load(cfg)
        if problems:
            event("house_rules_error", "house rules: " + "; ".join(problems))
        if rules:
            (ctx / FILE).write_text(context(rules))
        return bool(rules)
    except Exception as e:  # noqa: BLE001  never stops a run
        event("house_rules_error", f"could not write the house rules: {e}")
        return False


def violated(raw: Any, rules: list[Rule]) -> list[str]:
    """The names in a result's `house_rules` that really are rules, once each; anything else is dropped."""
    names = {r.name for r in rules}
    found = [n for n in raw if isinstance(n, str) and n in names] if isinstance(raw, list) else []
    return list(dict.fromkeys(found))
