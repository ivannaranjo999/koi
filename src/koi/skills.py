"""Skills: folders with a `SKILL.md` (plus data or scripts) that koi copies into a run's `ctx/skills/`.

Pure functions, no AI. Bundled skills live in `src/koi/skills/`; users add their own in
`config/skills/` (see paths.skills_dir); a user skill overrides a bundled one of the same name.
Skills are assigned per role (`skills.roles`) and can be overridden per workflow stage (`skills:`).
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from koi import paths

NAME_RE = re.compile(r"^[a-z0-9-]+$")
SKIP = {"__pycache__", ".git"}


@dataclass(frozen=True)
class Skill:
    name: str
    path: Path
    description: str
    source: str  # "bundled" | "user"


def bundled_dir() -> Path:
    return Path(__file__).resolve().parent / "skills"


def user_dir() -> Path:
    return paths.skills_dir()


def _description(skill_md: Path) -> str:
    """`description:` of the SKILL.md front matter (one line), else ''."""
    try:
        text = skill_md.read_text(errors="replace")
    except OSError:
        return ""
    if not text.startswith("---"):
        return ""
    head = text.split("\n---", 1)[0]
    for i, line in enumerate(head.splitlines()):
        m = re.match(r"description:\s*(.*)$", line)
        if m:
            val = m.group(1).strip()
            if val in (">", "|", ">-", "|-"):  # block scalar: join the indented lines
                rest = []
                for nxt in head.splitlines()[i + 1:]:
                    if nxt[:1] in (" ", "\t"):
                        rest.append(nxt.strip())
                    else:
                        break
                val = " ".join(rest)
            return " ".join(val.strip("\"'").split())
    return ""


def problems(folder: Path) -> list[str]:
    """Why `folder` is not a usable skill (empty list = fine)."""
    errs: list[str] = []
    if not NAME_RE.match(folder.name):
        errs.append(f"skill name {folder.name!r} must match [a-z0-9-]+")
    if not folder.is_dir():
        return errs + [f"skill {folder.name!r}: not a folder"]
    if not (folder / "SKILL.md").is_file():
        errs.append(f"skill {folder.name!r}: no SKILL.md")
    root = folder.resolve()
    for p in sorted(folder.rglob("*")):
        if p.is_symlink():
            try:
                p.resolve().relative_to(root)
            except ValueError:
                errs.append(f"skill {folder.name!r}: symlink {p.relative_to(folder)} points outside the folder")
    return errs


def _scan(base: Path, source: str) -> dict[str, Skill]:
    out: dict[str, Skill] = {}
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        if d.name in SKIP or d.name.startswith(".") or not d.is_dir() or problems(d):
            continue
        out[d.name] = Skill(d.name, d, _description(d / "SKILL.md"), source)
    return out


def discover() -> dict[str, Skill]:
    """name -> Skill; a user skill replaces a bundled one of the same name. Invalid folders are skipped."""
    return {**_scan(bundled_dir(), "bundled"), **_scan(user_dir(), "user")}


def validate(name: str) -> list[str]:
    """Errors for the skill `name` (empty = valid and found)."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        return [f"skill name {name!r} must match [a-z0-9-]+"]
    for base in (user_dir(), bundled_dir()):
        if (base / name).exists():
            return problems(base / name)
    return [f"unknown skill {name!r}"]


def check_names(where: str, names: Any, known: set[str] | dict | None = None) -> list[str]:
    """Shape and unknown-name errors for a list of skill names."""
    if not isinstance(names, list) or any(not isinstance(n, str) for n in names):
        return [f"{where}: skills must be a list of names"]
    known = set(discover()) if known is None else set(known)
    return [f"{where}: unknown skill {n!r} (bundled: {', '.join(sorted(known)) or 'none'}; "
            f"add your own in {user_dir()})" for n in names if n not in known]


def check_roles(roles: Any, known: set[str] | dict | None = None) -> list[str]:
    """Errors of a `skills.roles` mapping (role -> list of names)."""
    if roles is None:
        return []
    if not isinstance(roles, dict):
        return ["skills.roles must be a mapping of role -> list of skill names"]
    errs: list[str] = []
    for role, names in roles.items():
        errs += check_names(f"skills.roles.{role}", names, known)
    return errs


def for_stage(cfg: Any, stage: Any, role: str) -> list[str]:
    """Skill names for a run: the stage's `skills` (even `[]`), else the project's `skills.roles.<role>`
    (config already merges global under project per role), else none. Unknown names are dropped."""
    names = getattr(stage, "skills", None)
    if names is None:
        names = (getattr(getattr(cfg, "skills", None), "roles", None) or {}).get(role) or []
    known = discover()
    out: list[str] = []
    for n in names:
        if n in known and n not in out:
            out.append(n)
    return out


def install(names: list[str], dest: Path) -> list[Skill]:
    """Copy the named skills to `dest/<name>/` (skipping __pycache__ and .git). Returns the installed skills."""
    known = discover()
    done: list[Skill] = []
    for n in names:
        sk = known.get(n)
        if sk is None:
            continue
        target = dest / n
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(sk.path, target, ignore=shutil.ignore_patterns(*SKIP), symlinks=True)
        done.append(sk)
    return done
