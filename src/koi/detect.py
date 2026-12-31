"""Detect what the user already has (test command, git host, branches, rules files, AI CLIs, Docker).

No network, no AI; CI files are read by `koi.ci` (PyYAML). `which` and `run` are injectable so tests never touch the machine.
Every guess carries its source so `koi init` can say where it came from.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

RULES_FILES = ("CLAUDE.md", "AGENTS.md", "CONTRIBUTING.md", "CHANGELOG.md")
AI_CLIS = ("claude", "codex", "copilot", "gemini")


@dataclass
class Detected:
    verify_command: str | None = None
    verify_source: str | None = None
    git_host: str = "none"  # github | gitlab | gitea | other | none
    base_branch: str = "main"
    work_branch: str | None = None
    rules_files: list[str] = field(default_factory=list)
    ai_clis: list[str] = field(default_factory=list)
    default_tool: str | None = None
    docker: bool = False
    runner: str = "local"  # suggested runner

    def to_dict(self) -> dict:
        return asdict(self)


def _git(repo: Path, *args: str, run=subprocess.run) -> str:
    try:
        r = run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "").strip() if r.returncode == 0 else ""


DEFAULT_BRANCHES = ("main", "master")  # usual names of a default branch, best first
DEV_BRANCHES = ("dev", "develop")  # usual names of a separate work branch, best first


def detect_branch(repo: Path, run=subprocess.run) -> str:
    for b in DEFAULT_BRANCHES:
        if _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{b}", run=run):
            return b
    return _git(repo, "symbolic-ref", "--short", "HEAD", run=run) or "main"


def detect_work_branch(repo: Path, run=subprocess.run) -> str | None:
    for b in DEV_BRANCHES:
        if _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{b}", run=run):
            return b
    return None


def own_branches(repo: Path, run=subprocess.run) -> tuple[str, str | None]:
    """The branches a project with a history works on: (its default branch, its `dev` or `develop` branch when that is
    still in use). What the remote has counts, so a private `dev` is never pushed. Without a remote the local branches
    count, the checked-out one first (a dev branch only when it is the only choice): an old `master` beside it misleads
    nobody. Reads only what is already fetched."""
    def names(prefix: str) -> list[str]:
        refs = _git(repo, "for-each-ref", "--format=%(refname)", prefix, run=run).splitlines()
        return [r.removeprefix(prefix) for r in refs if r != f"{prefix}HEAD"]

    prefix = "refs/remotes/origin/"
    found = names(prefix)
    if not found:
        prefix = "refs/heads/"
        found = names(prefix)
    head = _git(repo, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", run=run).removeprefix("refs/remotes/origin/")
    here = _git(repo, "symbolic-ref", "-q", "--short", "HEAD", run=run)
    first = here if prefix == "refs/heads/" and here not in DEV_BRANCHES else head
    base = next((b for b in (first, *DEFAULT_BRANCHES, here) if b and b in found),
                found[0] if len(found) == 1 else detect_branch(repo, run=run))
    dev = next((b for b in DEV_BRANCHES if b in found and b != base
                and _in_use(repo, prefix + b, prefix + base, run)), None)
    return base, dev


def _in_use(repo: Path, dev: str, base: str, run) -> bool:
    """The dev branch has all work of the default branch, or its last commit is not older."""
    if _git(repo, "rev-list", "--count", "--no-merges", f"{dev}..{base}", run=run) == "0":
        return True
    at = [_git(repo, "log", "-1", "--format=%ct", ref, "--", run=run) for ref in (dev, base)]
    return all(at) and int(at[0]) >= int(at[1])


def _read(p: Path) -> str:
    try:
        return p.read_text(errors="replace")
    except OSError:
        return ""


def _ci_command(repo: Path) -> tuple[str, str] | None:
    """The test command a CI file runs: (command, source). Same parser as `koi.ci.detect_ci`."""
    from koi.ci import ci_test_command
    hit = ci_test_command(repo)
    return (hit[0], f"from {hit[1]}") if hit else None


def detect_verify_source(repo: Path) -> tuple[str | None, str | None]:
    ci = _ci_command(repo)
    if ci:
        return ci
    mk = repo / "Makefile"
    if any(re.match(r"^test\s*:", ln) for ln in _read(mk).splitlines()):
        return "make test", "from Makefile"
    pkg = repo / "package.json"
    if pkg.is_file():
        try:
            if json.loads(_read(pkg)).get("scripts", {}).get("test"):
                return "npm test", "from package.json"
        except (ValueError, AttributeError):
            pass
    tests = repo / "tests"
    for n in ("pytest.ini", "tox.ini", "pyproject.toml"):
        if (repo / n).is_file():
            return "python3 -m pytest -q", f"from {n}"
    if tests.is_dir() and any(tests.glob("test_*.py")):
        return "python3 -m pytest -q", "from tests/"
    if (repo / "Cargo.toml").is_file():
        return "cargo test", "from Cargo.toml"
    if (repo / "go.mod").is_file():
        return "go test ./...", "from go.mod"
    return None, None


def detect_verify(repo: Path) -> str | None:
    return detect_verify_source(repo)[0]


def host_of(url: str) -> str:
    if not url:
        return "none"
    m = re.match(r"^(?:[a-z+]+://)?(?:[^@/]+@)?([^/:]+)", url.strip(), re.I)
    host = m.group(1).lower() if m else ""
    if "github" in host:
        return "github"
    if "gitlab" in host:
        return "gitlab"
    if "gitea" in host or "codeberg" in host or "forgejo" in host:
        return "gitea"
    return "other" if host else "none"


def detect(repo: Path, which=shutil.which, run=subprocess.run) -> Detected:
    repo = Path(repo)
    d = Detected()
    try:
        d.verify_command, d.verify_source = detect_verify_source(repo)
    except Exception:  # detection must never stop setup
        pass
    d.git_host = host_of(_git(repo, "remote", "get-url", "origin", run=run))
    d.base_branch = detect_branch(repo, run=run)
    d.work_branch = detect_work_branch(repo, run=run)
    d.rules_files = [n for n in RULES_FILES if (repo / n).is_file()] + (["docs/"] if (repo / "docs").is_dir() else [])
    d.ai_clis = [c for c in AI_CLIS if which(c)]
    from koi import first_tool
    d.default_tool = first_tool.suggest(d.ai_clis)  # only a tool koi can run; the others are just listed
    if which("docker"):
        try:
            d.docker = run(["docker", "info"], capture_output=True, text=True, timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            d.docker = False
    d.runner = "docker" if d.docker else "local"
    return d


def summary_lines(d: Detected) -> list[str]:
    """Compact 'Detected:' block, one line per item."""
    out = [f"test command: {d.verify_command} ({d.verify_source})" if d.verify_command else "test command: none found",
           f"git host: {d.git_host}" + (" (origin)" if d.git_host != "none" else " (no origin remote)"),
           f"branches: {d.base_branch}" + (f", work branch {d.work_branch}" if d.work_branch else ""),
           "rules files: " + (", ".join(d.rules_files) or "none"),
           "AI CLIs: " + (", ".join(d.ai_clis) or "none") + (f" (default {d.default_tool})" if d.default_tool else ""),
           "docker: " + ("available" if d.docker else "not available") + f" (runner {d.runner})"]
    return out


LOCAL_NOTE = ("Docker was not found or is not running. The local runner runs agents directly on your machine "
              "without isolation; Docker isolates them.")


# pytest, also after leading env assignments (`PYTHONPATH=src python3 -m pytest -q`); group 1 is the whole start
_PYTEST_START = re.compile(r"^\s*((?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:python3? -m pytest|pytest))(?=\s|$)")
_HAS_N = re.compile(r"(^|\s)(-n\s*\S+|--numprocesses\b)")


def verify_cpu_count(setting: str = "", cores: int | None = None) -> str:
    """`limits.verify_cpus`: the setting, or half the machine's cores (at least 1) when empty."""
    if str(setting).strip():
        return str(setting).strip()
    import os
    n = cores if cores is not None else (os.cpu_count() or 2)
    return str(max(1, n // 2))


def is_pytest(cmd: str) -> bool:
    return bool(_PYTEST_START.match(cmd or ""))


def parallel_verify(cmd: str, cpus: str | int) -> str:
    """Run a pytest verify command with xdist (`-n <cpus>`) when the package is installed, serially otherwise.
    Other commands, and pytest commands that already have `-n`, are returned unchanged."""
    cmd = (cmd or "").strip()
    if not is_pytest(cmd) or _HAS_N.search(cmd):
        return cmd
    return f"if python3 -c 'import xdist' 2>/dev/null; then {cmd} -n {cpus}; else {cmd}; fi"


def related_tests(changed: list[str], test_files: list[str]) -> list[str]:
    """Test files related to the changed files: a changed `tests/test_*.py` itself, and for `src/<pkg>/mod.py`
    every `tests/test_mod*.py` (test_files: the repo's test files, relative paths)."""
    out: list[str] = []
    for f in changed:
        name = f.rsplit("/", 1)[-1]
        if f in test_files and name.startswith("test_") and f not in out:
            out.append(f)
        if name.endswith(".py") and not name.startswith("test_") and name != "__init__.py":
            stem = name[:-3]
            for t in test_files:
                tn = t.rsplit("/", 1)[-1]
                if tn.startswith(f"test_{stem}") and t not in out:
                    out.append(t)
    return sorted(out)


RELATED_MAX = 10  # with more related test files the first step takes longer than it can save


def related_first(cmd: str, related: list[str], full: str | None = None, cpus: str | int = 1) -> str:
    """`pytest -q <related>` (on `cpus` like the full run) before the full command `full` (default cmd); `&&`: a
    related failure stops at once. Only the full command when many files are related: it runs them anyway."""
    full = full or cmd
    if not related or len(related) > RELATED_MAX or not is_pytest(cmd):
        return full
    import shlex
    prefix = _PYTEST_START.match(cmd).group(1)
    first = f"{prefix} -q {' '.join(shlex.quote(r) for r in related)}"
    if len(related) > 1 and str(cpus) != "1":
        first = parallel_verify(first, cpus)
    return f"{first} && {full}"
