"""What kind of project a repository is: one that already has a history gets small changes only.

`koi init` looks once (`look`, read-only git) and writes the answer as settings; everything later asks `small(cfg)`,
never git, because the dashboard's container has no repository."""
from __future__ import annotations

import subprocess
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SMALL, NORMAL = "small", "normal"
CHOICES = (SMALL, NORMAL)  # of `--changes`
MIN_COMMITS = 20
MIN_DAYS = 30
START_SUBJECT = "Start project (created by koi)"  # the first commit of `projects.new_project`
NOT_COMMITTED = ("The files of the repository are not committed yet, and agents only see committed files: "
                 "they must be committed first (`git add`, then `git commit`).")
# Files that say nothing about how to build or test: a repository with only these has no code.
NOT_CODE = (".git", ".gitattributes", ".gitignore", ".ds_store")
NOT_CODE_STEMS = ("readme", "license", "licence")


@dataclass(frozen=True)
class Look:
    """What git says about a repository. The defaults are the answer when git cannot read it."""

    commits: int = 0  # counted up to MIN_COMMITS
    days: int = 0  # age of the first commit
    code: bool = False
    shallow: bool = False  # a clone without its older commits: the real history is longer than the one seen
    koi_made: bool = False  # koi's own source, or a project koi started from an idea

    @property
    def existing(self) -> bool:
        long = self.commits >= MIN_COMMITS or self.days >= MIN_DAYS or self.shallow
        return self.code and long and not self.koi_made


def is_code(name: str) -> bool:
    """Whether a file or folder at the top of a repository counts as code."""
    name = name.lower()
    return name not in NOT_CODE and name.split(".")[0] not in NOT_CODE_STEMS


def _git(repo: Path, *args: str) -> str:
    """Raises OSError, ValueError or SubprocessError when git cannot answer."""
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=60, check=True).stdout


def look(repo: Path) -> Look:
    """Never raises: setup must not stop because of a guess."""
    try:
        commits = int(_git(repo, "rev-list", "--count", f"--max-count={MIN_COMMITS}", "HEAD"))
        # one "commit SHA" line and one "TIME SUBJECT" line per first commit (joined histories have several)
        lines = _git(repo, "rev-list", "--max-parents=0", "--format=%at %s", "HEAD").splitlines()
        firsts = [ln.partition(" ") for ln in lines if ln and not ln.startswith("commit ")]
        return Look(commits=commits,
                    days=int((time.time() - min(int(at) for at, _, _ in firsts)) // 86400),
                    code=any(is_code(n) for n in _git(repo, "ls-tree", "-z", "--name-only", "HEAD").split("\0") if n),
                    shallow=_git(repo, "rev-parse", "--is-shallow-repository").strip() == "true",
                    koi_made=any(s == START_SUBJECT for _, _, s in firsts) or is_koi_source(repo))
    except (OSError, ValueError, subprocess.SubprocessError):
        return Look()


def runs_from(repo: Path) -> bool:
    """Whether the koi that runs now is the code of this repository."""
    import koi  # the package that runs (same folder as this module in a checkout)

    try:
        top = _git(Path(koi.__file__).resolve().parent, "rev-parse", "--show-toplevel").strip()
        return Path(top).resolve() == Path(repo).expanduser().resolve()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def is_koi_source(repo: Path) -> bool:
    """koi's own source, also when the koi that runs is installed somewhere else."""
    from koi.lifecycle import PACKAGE_NAME

    try:
        project = tomllib.loads((Path(repo) / "pyproject.toml").read_text(encoding="utf-8")).get("project")
    except (OSError, ValueError):
        project = None
    return (isinstance(project, dict) and project.get("name") == PACKAGE_NAME) or runs_from(repo)


# ------------------------------------------------------------------ commits
def has_commits(repo: Path) -> bool | None:
    """On any branch. None: git cannot read the repository."""
    try:
        return bool(_git(repo, "rev-list", "--all", "--max-count=1").strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _has_files(repo: Path) -> bool:
    return any(p.name != ".git" for p in Path(repo).iterdir())


def is_blank(repo: Path) -> bool:
    """No commit and no file: the only repository `koi init` commits to, because agents need a commit to start from."""
    return has_commits(repo) is False and not _has_files(repo)


def uncommitted(repo: Path) -> bool:
    """Files but no commit at all: the human has to commit them (`NOT_COMMITTED`)."""
    return has_commits(repo) is False and _has_files(repo)


# ------------------------------------------------------------------ the answer as settings
def choose(repo: Path, asked: str | None = None) -> str | None:
    """`asked` (`--changes`), else the guess: `small`, or None = nothing to write."""
    return asked or (SMALL if look(repo).existing else None)


def settings(kind: str | None) -> dict[str, Any]:
    """The values setup writes into the project's config. A `normal` someone asked for beats a machine-wide `small`."""
    if kind == SMALL:
        return {"code.small_changes": True, "auto_ideas.enabled": False, "architecture_review.enabled": False}
    return {"code.small_changes": False} if kind == NORMAL else {}


def git_settings(kind: str | None) -> dict[str, Any]:
    """The `git` values setup writes for an existing project beside its branches: releases are the owner's. Not part of
    `settings`: allowing changes of any size must not start releases."""
    return {"git.release": "manual"} if kind == SMALL else {}


def branches(branch: str, base: str, dev: str | None) -> tuple[str, str]:
    """(work branch, release branch) of an existing project whose tickets start from `branch`: one branch is both,
    except for the project's own dev branch. `base` and `dev` come from `detect.own_branches`."""
    return (branch, base) if branch == dev else (branch, branch)


def opens_prs(cfg: Any) -> bool:
    """Whether finished work should end as pull requests (without a token as links that open them). Asks git for the
    remote with the rule that publishing uses, so what setup says is what happens."""
    from koi import gitremote

    g = cfg.git
    return bool(g.push and g.open_pr and not g.auto_merge and gitremote.github_slug(cfg.repo, g.remote))


def ways(cfg: Any) -> str:
    """How finished work reaches the project, in one line."""
    g = cfg.git
    if g.auto_merge:
        lands = "merges by itself after review and tests"
    else:
        lands = "opens pull requests" if opens_prs(cfg) else "leaves finished branches for you to merge"
    return f"branches from {g.work_branch}, {lands}, {'koi releases' if g.release == 'auto' else 'you release'}"


def ways_hint(cfg: Any) -> str:
    """How to change what `ways` says."""
    return f"To change it: `koi -p {cfg.name} edit config`, the part `git:`"


def small(cfg: Any) -> bool:
    """Whether agents keep changes to this project small. The one question other modules ask."""
    return bool(cfg.code.small_changes)


def word(cfg: Any) -> str:
    return SMALL if small(cfg) else NORMAL


def sentence(cfg: Any) -> str:
    return "existing project: small changes only" if small(cfg) else "normal project: changes of any size"


def change_hint(cfg: Any) -> str:
    """How to change the answer after setup."""
    if not small(cfg):
        return f"To change it: `koi -p {cfg.name} set config code.small_changes true`"
    first, *rest = settings(SMALL)
    return f"To change it: `koi -p {cfg.name} set config {first} --default`, and the same for {' and '.join(rest)}"
