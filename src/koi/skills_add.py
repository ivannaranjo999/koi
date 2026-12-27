"""`koi skill add`: copy a skill from a local folder or from GitHub into config/skills/ (T-243, T-534).

A skill from GitHub steers the agents with its text, so a person sees it first: in a terminal koi shows it and asks.
Without a terminal (kAI) it shows it, copies nothing, and names the command for after the yes; that command holds the
commit, so what is copied is what was shown."""

from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

from koi import paths, prompt, skill_github, skills as sk, textfmt
from koi.kai import inside

SHOWN_FILES = 40


def fail(msg: str) -> SystemExit:
    print(f"koi: {msg}", file=sys.stderr)
    return SystemExit(1)


def cmd_add(args) -> int:
    if len(args.names) != 1:
        raise fail("koi skill add PATH|ADDRESS: give one folder that holds SKILL.md, or its address on GitHub")
    given = args.names[0]
    if skill_github.is_address(given) and not Path(given).exists():
        return _add_github(args, given)
    return _add_folder(args, given)


def _add_folder(args, given: str) -> int:
    src = Path(given).expanduser()
    if not src.is_dir():
        if inside.inside():
            raise fail(f"{_on_host(src)} is not visible to kAI, which sees only ~/.koi and the projects' repositories; "
                       f"run this on your computer: koi skill add {_quoted(_on_host(src))}")
        raise fail(f"{src} is not a folder")
    src = src.resolve()
    root = paths.skills_dir()
    if src.is_relative_to(root.resolve()) or root.resolve().is_relative_to(src):
        raise fail(f"that folder overlaps koi's skills folder ({root}); copy it somewhere else first")
    _refuse_taken(src.name, args.force)
    return _install(src)


def _on_host(path: Path) -> str:
    """The path as the human wrote it: in the container `~` is kAI's own home, not theirs."""
    home = os.environ.get("HOME", "")
    return f"~/{path.relative_to(home)}" if home and path.is_relative_to(home) else str(path)


def _quoted(path: str) -> str:
    return "~/" + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


def _refuse_taken(name: str, force: bool) -> None:
    if (paths.skills_dir() / name).exists() and not force:
        raise fail(f"user skill {name!r} already exists in {paths.skills_dir()}; pass --force to replace it")


def _install(src: Path, source: dict | None = None) -> int:
    """Check the folder and copy it into the skills folder, whole or not at all."""
    errs = sk.problems(src)
    if not errs and not sk._description(src / "SKILL.md"):
        errs.append("SKILL.md needs a description: line in its front matter (a run lists it in the prompt)")
    if errs:
        raise fail("; ".join(errs))
    root, name = paths.skills_dir(), src.name
    dest, tmp = root / name, root / f".{name}.tmp"
    root.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns(*sk.SKIP), symlinks=True)
    if source:
        (tmp / sk.SOURCE_FILE).write_text(json.dumps(source, indent=2) + "\n")
    if dest.exists():
        shutil.rmtree(dest)
    tmp.rename(dest)
    print(f"added user skill {name} ({len(sk.files(dest))} files) to {dest}")
    print(f"give it to a role: koi skill assign ROLE {name} [-p NAME]")
    return 0


# ------------------------------------------------------------------ GitHub
def _add_github(args, given: str) -> int:
    try:
        address = skill_github.parse(given)
        if args.yes and not address.commit:
            raise fail("--yes needs the address with the commit you looked at; "
                       "run it without --yes first, it prints that address")
        found = skill_github.fetch(address)
    except ValueError as e:
        raise fail(str(e))
    _refuse_taken(found.name, args.force)
    if not args.yes:
        print(show(found))
        if not prompt.interactive(args):
            force = " --force" if args.force else ""
            print("\nNothing was copied. Its text steers the agents that get it: add it only after a person said yes to "
                  f"what is shown here, with\n  koi skill add {shlex.quote(found.url)} --yes{force}")
            return 1
        if not prompt.confirm("\nIts text steers the agents that get it. Add this skill?", False):
            print("nothing changed")
            return 1
    with tempfile.TemporaryDirectory(prefix="koi-skill-") as tmp:
        folder = Path(tmp) / found.name
        try:
            skill_github.write(found, folder)
        except OSError as e:  # for example two names that this disk takes for one
            raise fail(f"cannot write the files of {found.name}: {e}; nothing was copied")
        return _install(folder, {"url": found.url, "commit": found.commit, "ref": found.ref, "licence": found.licence,
                                 "added": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})


def visible(text: str) -> str:
    """Foreign text for a terminal: control and invisible characters are written out, so nothing can hide."""
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn") else f"<U+{ord(c):04X}>"
                   for c in text.replace("\r\n", "\n"))


def show(found: skill_github.Found) -> str:
    """What a person decides on: the whole SKILL.md, then the facts."""
    files = [f"{f.path} ({textfmt.size_text(len(f.data))})" for f in found.files]
    more = len(files) - SHOWN_FILES
    facts = [("Skill", found.name), ("From", f"github.com/{found.repo}" + (f", folder {found.folder}" if found.folder else "")),
             ("Commit", f"{found.commit} of {found.date} " + (f"(now {found.ref})" if found.ref else "(from the address)")),
             ("Licence", found.licence or "none found: ask its author before you use it"),
             ("Size", f"{len(files)} file{'' if len(files) == 1 else 's'}, {textfmt.size_text(found.size)}"),
             ("Files", files[:SHOWN_FILES] + ([f"and {more} more"] if more > 0 else [])),
             ("Scripts", [f.path for f in found.files if f.is_script] or "none"),
             ("Read it", found.url)]
    text = "\n".join(f"  | {line}".rstrip() for line in found.text.splitlines())
    said = textfmt.kv([(k, [visible(x) for x in v] if isinstance(v, list) else visible(v)) for k, v in facts])
    return (f"SKILL.MD\n{visible(text)}\n\n{said}\n\nkoi ran nothing of it. An agent that gets the skill may run its scripts.")
