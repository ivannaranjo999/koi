"""Friendly questions for `koi init` / `koi project add` and the NEXT STEPS list. Never prints secret values."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def detect_verify(repo: Path) -> str | None:
    """Guess the command that tests the repo, or None."""
    pkg = repo / "package.json"
    if pkg.is_file():
        try:
            if json.loads(pkg.read_text()).get("scripts", {}).get("test"):
                return "npm test"
        except (OSError, ValueError, AttributeError):
            pass
    tests = repo / "tests"
    if (any((repo / n).is_file() for n in ("pytest.ini", "tox.ini", "pyproject.toml"))
            or (tests.is_dir() and any(tests.glob("test_*.py")))):
        return "python3 -m pytest -q"
    mk = repo / "Makefile"
    if mk.is_file():
        try:
            if any(line.startswith("test:") or line.startswith("test ") and ":" in line
                   for line in mk.read_text().splitlines()):
                return "make test"
        except OSError:
            pass
    if (repo / "go.mod").is_file():
        return "go test ./..."
    if (repo / "Cargo.toml").is_file():
        return "cargo test"
    return None


def _git(repo: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def detect_branch(repo: Path) -> str:
    for b in ("main", "master"):
        if _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{b}"):
            return b
    return _git(repo, "symbolic-ref", "--short", "HEAD") or "main"


def cancel() -> None:
    print("\ncancelled: nothing was written.", file=sys.stderr)
    raise SystemExit(1)


def ask(prompt: str, default: str = "", input_fn=None) -> str:
    shown = f"{prompt} [{default}]: " if default else f"{prompt}: "
    try:
        answer = (input_fn or input)(shown).strip()
    except (EOFError, KeyboardInterrupt):
        cancel()
    return answer or default


def ask_yes_no(prompt: str, default: bool = False, input_fn=None) -> bool:
    while True:
        a = ask(f"{prompt} (y/N)" if not default else f"{prompt} (Y/n)", "", input_fn).lower()
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False
        print("  please answer y or n")


def next_steps(cfg, checks, running: bool) -> list[str]:
    """Numbered, short steps for what is still missing."""
    from koi.config import load_global

    steps: list[str] = []
    for c in checks:
        if c.ok:
            continue
        if c.name.startswith("credentials"):
            var = "ANTHROPIC_API_KEY" if cfg.billing.mode == "api" else "CLAUDE_CODE_OAUTH_TOKEN"
            how = "Get an API key from console.anthropic.com, then" if var == "ANTHROPIC_API_KEY" \
                else "Run `claude setup-token`, then"
            steps.append(f"{how} paste it after {var}= in {cfg.dir / '.env'}")
        elif c.name == "docker":
            steps.append("Start Docker (or switch to `runner.kind: local` in koi.yaml)")
        elif c.name == "agent image":
            steps.append("Build the agent image: `koi image build`")
        elif c.name == "claude CLI":
            steps.append("Install Claude Code (https://claude.com/claude-code) so `claude` is on PATH")
        elif c.name == "remote":
            steps.append(f"Add a git remote (`git remote add {cfg.git.remote} <url>`) and check `git push` works, "
                         "or set `git.push: false` in koi.yaml")
        elif c.name == "base branch":
            steps.append(f"Make a first commit on {cfg.git.base_branch!r} or fix `git.base_branch` in koi.yaml")
        elif c.name == "repo":
            steps.append(f"Fix `repo:` in {cfg.dir / 'koi.yaml'}")
        elif c.name == "subscription usage":
            steps.append("Log in to Claude with your subscription: `claude /login`")
        elif c.required:
            steps.append(f"Fix {c.name}: {c.fix or c.detail}")
    if not running:
        steps.append("Start koi: `koi up -d`")
    steps.append('Give it a first idea: `koi idea "what you want built"`')
    steps.append(f"Watch it work on the dashboard: http://localhost:{load_global().dashboard_port}")
    if len(steps) == 2 and running:
        return ["All set."] + [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    return [f"{i}. {s}" for i, s in enumerate(steps, 1)]


def report(pdir: Path, running: bool) -> None:
    """Run doctor on the new project and print the NEXT STEPS."""
    from koi import config as config_mod, doctor

    cfg = config_mod.load(pdir)
    checks = doctor.run_checks(cfg)
    print("\nChecking the setup:")
    for c in checks:
        print("  " + c.line().replace("\n", "\n  "))
    lines = next_steps(cfg, checks, running)
    print("\nNEXT STEPS" if lines[0] != "All set." else "\nAll set. NEXT STEPS")
    print("\n".join(lines[1:] if lines[0] == "All set." else lines))
