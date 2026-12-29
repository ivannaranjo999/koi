"""`koi doctor` checks for skills: whether each one assigned to a role would load in a run, and whether runs open it.

`koi.doctor` re-exports it; it is imported inside functions because it imports this module."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from koi.config import Config

if TYPE_CHECKING:
    from koi.doctor import Check


_SKILL_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _skill_problems(folder: Path) -> list[str]:
    """Why a skill would not load in a run (empty = it loads): the folder is valid, SKILL.md is readable, and
    relative markdown links in SKILL.md point at files that exist inside the folder (the run copies only that)."""
    from koi import skills as skills_mod
    errs = skills_mod.problems(folder)
    if errs:
        return errs
    try:
        text = (folder / "SKILL.md").read_text(errors="replace")
    except OSError as e:
        return [f"SKILL.md unreadable: {e.strerror or e}"]
    root = folder.resolve()
    for target in _SKILL_LINK.findall(text):
        rel = target.split("#", 1)[0]
        if not rel or rel.startswith("#") or "://" in rel or rel.startswith("mailto:"):
            continue
        try:
            (folder / rel).resolve().relative_to(root)
        except ValueError:
            errs.append(f"link {rel} points outside the skill folder")
            continue
        if not (folder / rel).exists():
            errs.append(f"link {rel} not found")
    return errs


def check_skill_use(cfg: Config) -> list[Check]:
    """A hint per skill that none of a fair number of runs opened. Only for `koi doctor`: what to do about it is the
    person's choice, so the hourly health scan must not file it."""
    from koi import skill_users
    from koi.doctor import Check
    return [Check(f"skill use {name}", False,
                  f"none of the {runs} runs that got {name} in the last {skill_users.RECENT_DAYS} days opened it",
                  "say in the description: of its SKILL.md when it helps, or take it from the role (koi get skills)",
                  required=False) for name, runs in sorted(skill_users.never_opened(cfg).items())]


def check_skills(cfg: Config) -> list[Check]:
    """Per role: the skills it gets and whether each loads. Warnings only."""
    from koi.doctor import Check
    from koi import skills as skills_mod
    roles = getattr(getattr(cfg, "skills", None), "roles", None) or {}
    if not roles:
        return [Check("skills", True, "none assigned to a role (koi get skills; koi skill assign ROLE NAME)",
                      required=False)]
    known = skills_mod.discover()
    out: list[Check] = []
    for role in sorted(roles):
        good, bad = [], []
        for name in roles[role] or []:
            sk = known.get(name)
            if sk is None:
                bad.append(f"{name} (not found)")
                continue
            errs = _skill_problems(sk.path)
            if errs:
                bad.append(f"{name} ({'; '.join(errs)})")
            else:
                good.append(name)
        detail = ", ".join(good) or "none"
        if bad:
            detail += "; broken: " + "; ".join(bad)
        out.append(Check(f"skills {role}", not bad, detail,
                         "fix the skill (koi get skills) or unassign it (koi skill assign ROLE ...)" if bad else "",
                         required=False))
    return out
