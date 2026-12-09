"""Friendly questions for `koi init` / `koi project add` and the NEXT STEPS list. Never prints secret values."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from koi import prompt as prompt_mod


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


def ask(prompt: str, default: str = "", input_fn=None) -> str:
    return prompt_mod.ask(prompt, default, input_fn)


def ask_yes_no(prompt: str, default: bool = False, input_fn=None) -> bool:
    return prompt_mod.confirm(prompt, default, input_fn)


def next_steps(cfg, checks, running: bool) -> list[str]:
    """Numbered, short steps for what is still missing."""
    from koi import paths
    from koi.config import load_global

    steps: list[str] = []
    for c in checks:
        if c.ok:
            continue
        if c.name.startswith("credentials"):
            var = "ANTHROPIC_API_KEY" if cfg.billing.mode == "api" else "CLAUDE_CODE_OAUTH_TOKEN"
            how = "Get an API key from console.anthropic.com, then" if var == "ANTHROPIC_API_KEY" \
                else "Run `claude setup-token`, then"
            steps.append(f"{how} paste it after {var}= in {paths.secrets_env()}")
        elif c.name == "docker":
            steps.append(f"Start Docker (or switch to `runner.kind: local` in {cfg.config_path})")
        elif c.name == "agent image":
            steps.append("Build the agent image: `koi image build`")
        elif c.name == "claude CLI":
            steps.append("Install Claude Code (https://claude.com/claude-code) so `claude` is on PATH")
        elif c.name == "remote":
            steps.append(f"Add a git remote (`git remote add {cfg.git.remote} <url>`) and check `git push` works, "
                         f"or set `git.push: false` in {cfg.config_path}")
        elif c.name == "base branch":
            steps.append(f"Make a first commit on {cfg.git.release_branch!r} or fix `git.release_branch` in {cfg.config_path}")
        elif c.name == "repo":
            steps.append(f"Fix `repo:` in {cfg.config_path}")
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

    cfg = config_mod.load(pdir.name)
    checks = doctor.run_checks(cfg)
    print("\nChecking the setup:")
    for c in checks:
        print("  " + c.line().replace("\n", "\n  "))
    lines = next_steps(cfg, checks, running)
    print("\nNEXT STEPS" if lines[0] != "All set." else "\nAll set. NEXT STEPS")
    print("\n".join(lines[1:] if lines[0] == "All set." else lines))
