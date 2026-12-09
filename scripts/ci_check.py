#!/usr/bin/env python3
"""Reproduce the GitHub CI job locally: clean clone of the committed ref, fresh venv, scrubbed env.

Usage: python3 scripts/ci_check.py [--ref HEAD] [--python PY ...]
Exit: 0 all runs passed, 1 tests failed / dirty tree, 3 install failed (CI parity not verified).
Stdlib only.
"""
from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_PYTEST = "python -m pytest -q -rfE --tb=short"
EXTRA_PYTHONS = ("python3.11", "python3.13")
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "TERM", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
            "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_CERT", "HTTP_PROXY", "HTTPS_PROXY",
            "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")


def run_lines(workflow_dir: Path) -> list[str]:
    """All `run:` commands from workflow files (simple line scan, no YAML lib)."""
    out: list[str] = []
    for f in sorted(workflow_dir.glob("*.y*ml")):
        lines = f.read_text().splitlines()
        i = 0
        while i < len(lines):
            s = lines[i].strip().lstrip("- ").strip()
            if s.startswith("run:"):
                val = s[4:].strip()
                if val in ("|", ">", "|-", ">-"):
                    indent = len(lines[i]) - len(lines[i].lstrip())
                    i += 1
                    while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                        if lines[i].strip():
                            out.append(lines[i].strip())
                        i += 1
                    continue
                if val:
                    out.append(val)
            i += 1
    return out


def parse_workflow(workflow_dir: Path) -> tuple[str, list[str]]:
    """Return (pytest command, git config commands) from the workflow."""
    pytest_cmd = DEFAULT_PYTEST
    git_cfg: list[str] = []
    for c in run_lines(workflow_dir):
        if "pytest" in c and "pip install" not in c:
            pytest_cmd = c
        elif c.startswith("git config --global"):
            git_cfg.append(c)
    return pytest_cmd, git_cfg


def dirty_files(repo: Path) -> list[str]:
    r = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def scrubbed_env(home: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    base = os.environ if base is None else base
    env = {k: base[k] for k in KEEP_ENV if k in base}
    env["HOME"] = str(home)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


def tail(text: str, n: int = 40) -> str:
    return "\n".join(text.splitlines()[-n:])


def run(cmd, cwd, env):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)


def check_interpreter(py: str, clone: Path, tmp: Path, pytest_cmd: str, env: dict[str, str], runner=run) -> tuple[int, str]:
    """Return (0 pass | 1 test fail | 3 install fail, output)."""
    venv = tmp / ("venv-" + Path(py).name)
    r = runner([py, "-m", "venv", str(venv)], clone, env)
    if r.returncode:
        return 3, r.stdout + r.stderr
    vpy = str(venv / "bin" / "python")
    venv_env = dict(env, PATH=str(venv / "bin") + os.pathsep + env.get("PATH", ""), VIRTUAL_ENV=str(venv))
    r = runner([vpy, "-m", "pip", "install", "-e", ".[dev]"], clone, venv_env)
    if r.returncode:
        return 3, r.stdout + r.stderr
    argv = shlex.split(pytest_cmd)
    if argv and argv[0] in ("python", "python3"):
        argv[0] = vpy
    r = runner(argv, clone, venv_env)
    return (0 if r.returncode == 0 else 1), r.stdout + r.stderr


def main(argv: list[str] | None = None, runner=run) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ref", default="HEAD")
    ap.add_argument("--python", action="append", dest="pythons")
    ap.add_argument("--repo", default=".")
    args = ap.parse_args(argv)
    repo = Path(args.repo).resolve()

    dirty = dirty_files(repo)
    if dirty:
        print("FAIL: working tree is not clean; CI only sees committed files:")
        print("\n".join("  " + d for d in dirty))
        return 1

    pythons = args.pythons or [sys.executable or "python3"] + [p for p in EXTRA_PYTHONS if shutil.which(p)]
    skipped = [p for p in (args.pythons or []) if not shutil.which(p)]
    pythons = [p for p in pythons if p not in skipped]
    if not args.pythons:
        skipped = [p for p in EXTRA_PYTHONS if not shutil.which(p)]
    for p in skipped:
        print(f"skipped {p}: not on PATH")

    tmp = Path(tempfile.mkdtemp(prefix="ci-check-"))
    try:
        clone = tmp / "clone"
        r = subprocess.run(["git", "clone", "--no-local", "-q", str(repo), str(clone)], capture_output=True, text=True)
        if r.returncode == 0:
            r = subprocess.run(["git", "checkout", "-q", args.ref], cwd=clone, capture_output=True, text=True)
            if r.returncode:  # ref may exist only locally (branch): fetch it from the source repo
                subprocess.run(["git", "fetch", "-q", str(repo), args.ref], cwd=clone)
                r = subprocess.run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=clone, capture_output=True, text=True)
        if r.returncode:
            print("FAIL: cannot clone ref", args.ref, r.stderr)
            return 1
        home = tmp / "home"
        home.mkdir()
        env = scrubbed_env(home)
        pytest_cmd, git_cfg = parse_workflow(clone / ".github" / "workflows")
        for c in git_cfg:
            subprocess.run(shlex.split(c), cwd=clone, env=env, capture_output=True)
        results: dict[str, int] = {}
        for py in pythons:
            print(f"== {py}: fresh venv, pip install -e '.[dev]', {pytest_cmd}")
            code, out = check_interpreter(py, clone, tmp, pytest_cmd, env, runner)
            results[py] = code
            print({0: "PASS", 1: "FAIL (tests)", 3: "INSTALL FAILED"}[code])
            if code:
                print(tail(out))
        if not results:
            print("FAIL: no interpreter ran")
            return 1
        if 1 in results.values():
            return 1
        if 3 in results.values():
            print("CI parity not verified: install/venv failed (offline?)")
            return 3
        print("CI parity OK:", ", ".join(results))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
