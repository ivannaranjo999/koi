"""CI parity: replay a repo's CI job locally (clean clone, scrubbed env, fresh env per runtime version).

Uses `koi.ci.detect_ci` for the commands and versions. No AI, stdlib only. Commands run through an injectable
`runner` (same call shape as `subprocess.run`), so tests never install anything.
Exit codes: 0 pass, 1 tests failed / dirty tree / bad ref, 3 install failed, 4 a CI runtime is missing.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from koi.ci import CiInfo, detect_ci

KEEP_ENV = ("PATH", "LANG", "LC_ALL", "TERM", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
            "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_CERT", "HTTP_PROXY", "HTTPS_PROXY",
            "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
COVERS_PREFIX = "koi-ci-covers: "
_TOOL = {"node": "node", "go": "go"}
_PYISH = re.compile(r"\b(pip3?|python3?|pytest|tox|poetry|uv)\b")


@dataclass
class Result:
    code: int = 0
    covers: list[str] = field(default_factory=list)  # test commands that ran green in every environment
    lines: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # e.g. "python 3.11"

    @property
    def output(self) -> str:
        return "\n".join(self.lines)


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


def git_config_lines(workflow_dir: Path) -> list[str]:
    """`git config --global ...` lines from workflow `run:` steps (tests that commit need an identity)."""
    out: list[str] = []
    for f in sorted(workflow_dir.glob("*.y*ml")) if workflow_dir.is_dir() else []:
        for ln in f.read_text().splitlines():
            s = ln.strip().lstrip("- ").strip()
            if s.startswith("run:"):
                s = s[4:].strip()
            if s.startswith("git config --global"):
                out.append(s)
    return out


def _run(cmd, cwd, env):
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)


def _python_for(version: str) -> str:
    """Executable name for a CI python version ('3.11', '3.12.1', '3.x', '3')."""
    m = re.match(r"^(\d+)\.(\d+)", version)
    return f"python{m.group(1)}.{m.group(2)}" if m else "python3"


def _resolve_python(version: str | None) -> str | None:
    if version is None:
        return sys.executable or shutil.which("python3")
    if version.startswith("python") or "/" in version:
        return shutil.which(version)
    cur = f"{sys.version_info.major}.{sys.version_info.minor}"
    exe = _python_for(version)
    if exe == f"python{cur}" and sys.executable:
        return sys.executable
    return shutil.which(exe) or _uv_python(version)


def _uv_python(version: str, timeout_s: int = 600) -> str | None:
    """A CI python the machine lacks, via `uv` when it is on PATH: `uv python find`, else install then find.
    Install needs the network; any failure or timeout returns None (exit 4, parity not verified)."""
    uv = shutil.which("uv")
    m = re.match(r"^(\d+\.\d+(?:\.\d+)?)", version)
    if not uv or not m:
        return None
    v = m.group(1)

    def find() -> str | None:
        try:
            p = subprocess.run([uv, "python", "find", v], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        path = (p.stdout or "").strip().splitlines()
        return path[-1].strip() if p.returncode == 0 and path else None

    found = find()
    if found:
        return found
    try:
        p = subprocess.run([uv, "python", "install", v], capture_output=True, text=True, timeout=timeout_s)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return find() if p.returncode == 0 else None


def _commands(cmds: list[str], cwd: Path, env: dict[str, str], runner) -> tuple[list[str], str]:
    """Run shell commands in order. Returns (commands that passed, output of the first failure or '')."""
    ok: list[str] = []
    for c in cmds:
        r = runner(["sh", "-c", c], cwd, env)
        if r.returncode:
            return ok, f"$ {c}\n{r.stdout}{r.stderr}"
        ok.append(c)
    return ok, ""


def _check_env(label: str, env: dict[str, str], clone: Path, info: CiInfo, runner, res: Result,
               setup=None) -> tuple[int, list[str]]:
    """Install then test in one environment. Returns (0 | 1 test fail | 3 install fail, green test commands)."""
    res.lines.append(f"== {label}: install {info.install or '-'}, test {info.test}")
    if setup:
        r = setup(env)
        if r:
            res.lines += ["INSTALL FAILED", tail(r)]
            return 3, []
    _, err = _commands(info.install, clone, env, runner)
    if err:
        res.lines += ["INSTALL FAILED", tail(err)]
        return 3, []
    green, err = _commands(info.test, clone, env, runner)
    if err:
        res.lines += ["FAIL (tests)", tail(err)]
        return 1, green
    res.lines.append("PASS")
    return 0, green


def _clone(repo: Path, ref: str, dest: Path) -> str:
    r = subprocess.run(["git", "clone", "--no-local", "-q", str(repo), str(dest)], capture_output=True, text=True)
    if r.returncode == 0:
        r = subprocess.run(["git", "checkout", "-q", ref], cwd=dest, capture_output=True, text=True)
        if r.returncode:  # the ref may exist only locally (branch): fetch it from the source repo
            subprocess.run(["git", "fetch", "-q", str(repo), ref], cwd=dest, capture_output=True)
            r = subprocess.run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=dest, capture_output=True, text=True)
    return (r.stderr or "git failed") if r.returncode else ""


def run(repo: Path, ref: str = "HEAD", info: CiInfo | None = None, runner=subprocess.run,
        pythons: list[str] | None = None) -> Result:
    """Replay CI for `ref` of `repo`. `runner(cmd, cwd, env)` must return an object with returncode/stdout/stderr.

    The default `runner` is a real subprocess call; pass `pythons` to override the versions taken from CI.
    """
    repo = Path(repo).resolve()
    res = Result()
    if runner is subprocess.run:
        runner = _run
    dirty = dirty_files(repo)
    if dirty:
        res.code = 1
        res.lines = ["FAIL: working tree is not clean; CI only sees committed files:"] + ["  " + d for d in dirty]
        return res
    tmp = Path(tempfile.mkdtemp(prefix="ci-check-"))
    try:
        clone = tmp / "clone"
        err = _clone(repo, ref, clone)
        if err:
            res.code = 1
            res.lines = [f"FAIL: cannot clone ref {ref} {err}"]
            return res
        info = info if info is not None else detect_ci(clone)
        if not info.test:
            res.code = 1
            res.lines = ["FAIL: no test command found (no CI file and no verify command detected)"]
            return res
        home = tmp / "home"
        home.mkdir()
        env = scrubbed_env(home)
        for c in git_config_lines(clone / ".github" / "workflows"):
            subprocess.run(shlex.split(c), cwd=clone, env=env, capture_output=True)
        res.lines.append(f"CI source: {info.source}" + ("" if info.found else " (no CI tests found; verify command)"))

        runs: list[tuple[str, int, list[str]]] = []
        versions = pythons if pythons is not None else info.runtimes.get("python", [])
        cmds_text = " ".join(info.install + info.test)
        other = [k for k in _TOOL if k in info.runtimes]
        use_python = bool(versions) or (not other and bool(_PYISH.search(cmds_text)))
        if use_python:
            for v in versions or [None]:
                py = _resolve_python(v)
                if not py:
                    res.missing.append(f"python {v}")
                    res.lines.append(f"MISSING: python {v} ({_python_for(v)} not on PATH)")
                    continue
                venv = tmp / f"venv-{v or 'current'}"
                venv_env = dict(env, PATH=str(venv / "bin") + os.pathsep + env.get("PATH", ""),
                                VIRTUAL_ENV=str(venv))

                def setup(_e, py=py, venv=venv):
                    r = runner([py, "-m", "venv", str(venv)], clone, env)
                    return (r.stdout + r.stderr) or "venv failed" if r.returncode else ""

                code, green = _check_env(f"python {v or 'current'}", venv_env, clone, info, runner, res, setup)
                runs.append((f"python {v}", code, green))
        else:
            for lang in other or [None]:
                tool = _TOOL.get(lang) if lang else None
                if tool and not shutil.which(tool):
                    res.missing.append(f"{lang} {', '.join(info.runtimes[lang])}")
                    res.lines.append(f"MISSING: {lang} ({tool} not on PATH)")
                    continue
                if lang:
                    res.lines.append(f"note: {lang} {info.runtimes[lang]} runs with the {tool} on PATH")
                code, green = _check_env(lang or "direct", env, clone, info, runner, res)
                runs.append((lang or "direct", code, green))
        codes = [c for _, c, _ in runs]
        if 1 in codes:
            res.code = 1
        elif 3 in codes:
            res.code = 3
            res.lines.append("CI parity not verified: install/venv failed (offline?)")
        elif res.missing:
            res.code = 4
            res.lines.append("CI parity not verified: missing runtime(s): " + "; ".join(res.missing))
        elif not runs:
            res.code = 1
            res.lines.append("FAIL: nothing ran")
        else:
            res.lines.append("CI parity OK: " + ", ".join(n for n, _, _ in runs))
        if runs:
            common = set.intersection(*(set(g) for _, _, g in runs))
            res.covers = [c for c in info.test if c in common]
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None, runner=subprocess.run) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="koi ci-check", description="Replay the repo's CI locally (clean clone, "
                                 "scrubbed env, fresh env per runtime version). Exit 0 pass, 1 failed/dirty, "
                                 "3 install failed, 4 a CI runtime is missing.")
    ap.add_argument("--ref", default="HEAD", help="committed ref to check (default HEAD)")
    ap.add_argument("--repo", default=".", help="repository (default: current directory)")
    ap.add_argument("--python", action="append", dest="pythons", help="python version/executable override (repeatable)")
    args = ap.parse_args(argv)
    res = run(Path(args.repo), args.ref, runner=runner, pythons=args.pythons)
    print(res.output)
    if res.covers:  # machine-readable, last line: koi's engine reads it to skip a verify the check already ran
        print(COVERS_PREFIX + json.dumps(res.covers))
    return res.code


if __name__ == "__main__":  # `python3 -m koi.ci_parity` = `koi ci-check` (used where `koi` is not installed)
    raise SystemExit(main())
