"""Detect what the user already has (test command, git host, branches, rules files, AI CLIs, Docker).

Pure and stdlib only: no network, no AI. `which` and `run` are injectable so tests never touch the machine.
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
AI_CLIS = ("claude", "codex", "gemini")
_TEST_RUN = re.compile(r"\b(pytest|npm (run )?test|npm t|yarn test|pnpm test|cargo test|go test|make test|tox)\b")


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
    issue_tracker: str | None = None  # host hint only (github/gitlab)
    check_command: str | None = None  # proposed CI-parity command: `koi ci-check` when CI was found, else the verify command
    check_source: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _git(repo: Path, *args: str, run=subprocess.run) -> str:
    try:
        r = run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "").strip() if r.returncode == 0 else ""


def detect_branch(repo: Path, run=subprocess.run) -> str:
    for b in ("main", "master"):
        if _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{b}", run=run):
            return b
    return _git(repo, "symbolic-ref", "--short", "HEAD", run=run) or "main"


def detect_work_branch(repo: Path, run=subprocess.run) -> str | None:
    for b in ("dev", "develop"):
        if _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{b}", run=run):
            return b
    return None


def _read(p: Path) -> str:
    try:
        return p.read_text(errors="replace")
    except OSError:
        return ""


def _ci_command(repo: Path) -> tuple[str, str] | None:
    """The test command a CI file runs: (command, source)."""
    files = sorted((repo / ".github" / "workflows").glob("*.y*ml")) if (repo / ".github" / "workflows").is_dir() else []
    files.append(repo / ".gitlab-ci.yml")
    for f in files:
        if not f.is_file():
            continue
        in_script = False
        for raw in _read(f).splitlines():
            line = raw.strip()
            m = re.match(r"^-?\s*(?:run|script):\s*(.*)$", line)
            if m:
                in_script = f.name == ".gitlab-ci.yml" and not m.group(1)
                cmd = m.group(1).strip().strip("\"'")
            elif in_script and line.startswith("- "):
                cmd = line[2:].strip().strip("\"'")
            else:
                if line and not line.startswith("#") and not line.startswith("- "):
                    in_script = False
                continue
            # Skip install steps such as `pip install pytest && ...`: they mention a test tool but set up, not test.
            is_install = "pip install" in cmd.split("&&")[0]
            if cmd and cmd not in ("|", ">") and _TEST_RUN.search(cmd) and not is_install:
                hit = next((p.strip() for p in cmd.split("&&") if _TEST_RUN.search(p)), cmd)
                return hit, f"from {f.relative_to(repo)}"
    return None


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
    try:
        from koi.ci import detect_ci
        ci = detect_ci(repo)
        if ci.found:
            d.check_command, d.check_source = "koi ci-check", "CI file found: " + ci.source
        elif d.verify_command:
            d.check_command, d.check_source = d.verify_command, d.verify_source
    except Exception:  # noqa: BLE001
        pass
    d.git_host = host_of(_git(repo, "remote", "get-url", "origin", run=run))
    d.issue_tracker = d.git_host if d.git_host in ("github", "gitlab") else None
    d.base_branch = detect_branch(repo, run=run)
    d.work_branch = detect_work_branch(repo, run=run)
    d.rules_files = [n for n in RULES_FILES if (repo / n).is_file()] + (["docs/"] if (repo / "docs").is_dir() else [])
    d.ai_clis = [c for c in AI_CLIS if which(c)]
    d.default_tool = "claude" if "claude" in d.ai_clis else (d.ai_clis[0] if d.ai_clis else None)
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


def related_first(cmd: str, related: list[str], full: str | None = None) -> str:
    """`pytest -q <related>` before the full command `full` (default cmd); `&&`: a related failure stops at once."""
    full = full or cmd
    if not related or not is_pytest(cmd):
        return full
    import shlex
    prefix = _PYTEST_START.match(cmd).group(1)
    return f"{prefix} -q {' '.join(shlex.quote(r) for r in related)} && {full}"
