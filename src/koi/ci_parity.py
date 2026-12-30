"""CI parity: replay a repo's CI job locally (clean clone, scrubbed env, fresh env per runtime version).

Uses `koi.ci.detect_ci` for the commands and versions. No AI, stdlib only. Commands run through an injectable
`runner` (same call shape as `subprocess.run`), so tests never install anything.
Exit codes: 0 pass, 1 tests failed / dirty tree / bad ref, 3 install failed, 4 a CI runtime is missing.
Speed: the CI runtime versions (e.g. python 3.11 and 3.13) run side by side, each in its own clone, and a pytest
test command gets xdist (`-n <cpus>`) when the project installs it, with `--cpus` shared between the versions.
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

from concurrent.futures import ThreadPoolExecutor

from koi.ci import CiInfo, detect_ci
from koi.detect import parallel_verify, verify_cpu_count

KEEP_ENV = ("PATH", "LANG", "LC_ALL", "TERM", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
            "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_CERT", "HTTP_PROXY", "HTTPS_PROXY",
            "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
            "PIP_CACHE_DIR", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR")  # download caches only (see runners.docker)
COVERS_PREFIX = "koi-ci-covers: "
_TOOL = {"node": "node", "go": "go"}
_COMMAND = re.compile(r"\s*koi\s+[a-z]+\s+ci-check(?!\S)(.*)", re.S)  # any word: a project keeps the command it was set up with
_PYISH = re.compile(r"\b(pip3?|python3?|pytest|tox|poetry|uv)\b")


def module_command(command: str, python: str = "python3") -> str | None:
    """`koi WORD ci-check [args]` as `PYTHON -m koi.ci_parity [args]`, for the test commands of a merge: no
    `koi` on PATH is needed (both runners use it). `python`: how a shell starts Python there. None for any other command."""
    m = _COMMAND.fullmatch(command)
    return f"{python} -m koi.ci_parity{m[1].rstrip()}" if m else None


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


def _commands(cmds: list[str], cwd: Path, env: dict[str, str], runner, wrap=None) -> tuple[list[str], str]:
    """Run shell commands in order (`wrap(c)` is what runs, e.g. pytest with xdist; `c` is what is reported).
    Returns (commands that passed, output of the first failure or '')."""
    ok: list[str] = []
    for c in cmds:
        r = runner(["sh", "-c", wrap(c) if wrap else c], cwd, env)
        if r.returncode:
            return ok, f"$ {c}\n{r.stdout}{r.stderr}"
        ok.append(c)
    return ok, ""


_N_AUTO = re.compile(r"(^|\s)(-n\s*|--numprocesses[=\s])(auto|logical)(?=\s|$)")


def _xdist(cmd: str, cpus: int) -> str:
    """A pytest command with xdist on this check's CPU share: `-n auto` becomes `-n <cpus>` (auto would count the
    whole machine in every version running at once); without `-n` it gets one when xdist is installed."""
    if _N_AUTO.search(cmd):
        return _N_AUTO.sub(lambda m: f"{m.group(1)}{m.group(2)}{cpus}", cmd)
    return parallel_verify(cmd, cpus)


def _check_env(label: str, env: dict[str, str], clone: Path, info: CiInfo, runner, res: Result,
               setup=None, cpus: int = 1) -> tuple[int, list[str]]:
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
    wrap = (lambda c: _xdist(c, cpus)) if cpus > 1 else None
    green, err = _commands(info.test, clone, env, runner, wrap)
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
        pythons: list[str] | None = None, cpus: int | None = None) -> Result:
    """Replay CI for `ref` of `repo`. `runner(cmd, cwd, env)` must return an object with returncode/stdout/stderr.

    The default `runner` is a real subprocess call; pass `pythons` to override the versions taken from CI.
    `cpus`: CPUs for the whole check (default half the machine's cores), shared by the versions that run at once.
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
            envs = []  # (version, python): resolved one by one (a missing one may be installed with uv)
            for v in versions or [None]:
                py = _resolve_python(v)
                if not py:
                    res.missing.append(f"python {v}")
                    res.lines.append(f"MISSING: python {v} ({_python_for(v)} not on PATH)")
                    continue
                envs.append((v, py))
            total = max(1, int(cpus) if cpus else int(verify_cpu_count("")))
            share = max(1, total // max(1, len(envs)))

            def one(v, py, k):
                part = Result()
                # each version gets its own clone: tests may write into the tree, and they run at the same time
                where = clone if k == 0 else tmp / f"clone-{k}"
                if k:
                    err = _clone(repo, ref, where)
                    if err:
                        part.lines.append(f"== python {v or 'current'}: cannot clone ref {ref} {err}")
                        return f"python {v}", 1, [], part
                    for c in git_config_lines(where / ".github" / "workflows"):
                        subprocess.run(shlex.split(c), cwd=where, env=env, capture_output=True)
                venv = tmp / f"venv-{v or 'current'}"
                venv_env = dict(env, PATH=str(venv / "bin") + os.pathsep + env.get("PATH", ""),
                                VIRTUAL_ENV=str(venv))

                def setup(_e, py=py, venv=venv, where=where):
                    r = runner([py, "-m", "venv", str(venv)], where, env)
                    return (r.stdout + r.stderr) or "venv failed" if r.returncode else ""

                code, green = _check_env(f"python {v or 'current'}", venv_env, where, info, runner, part, setup,
                                         cpus=share)
                return f"python {v}", code, green, part

            if len(envs) > 1:
                res.lines.append(f"note: {len(envs)} python versions run side by side, {share} CPU(s) each")
            with ThreadPoolExecutor(max_workers=max(1, len(envs))) as pool:
                done = list(pool.map(lambda a: one(*a), [(v, py, k) for k, (v, py) in enumerate(envs)]))
            for name, code, green, part in done:  # report in CI order
                res.lines += part.lines
                runs.append((name, code, green))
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

    ap = argparse.ArgumentParser(prog="koi run ci-check", description="Replay the repo's CI locally (clean clone, "
                                 "scrubbed env, fresh env per runtime version). Exit 0 pass, 1 failed/dirty, "
                                 "3 install failed, 4 a CI runtime is missing.")
    ap.add_argument("--ref", default="HEAD", help="committed ref to check (default HEAD)")
    ap.add_argument("--repo", default=".", help="repository (default: current directory)")
    ap.add_argument("--python", action="append", dest="pythons", help="python version/executable override (repeatable)")
    ap.add_argument("--cpus", type=int, default=None,
                    help="CPUs for the whole check, shared by the versions that run at once (default: half the "
                         "machine's cores); a pytest command gets xdist -n when the project installs it; 1 = serial")
    args = ap.parse_args(argv)
    res = run(Path(args.repo), args.ref, runner=runner, pythons=args.pythons, cpus=args.cpus)
    print(res.output)
    if res.covers:  # machine-readable, last line: the test commands that ran green in every environment
        print(COVERS_PREFIX + json.dumps(res.covers))
    return res.code


if __name__ == "__main__":  # `python3 -m koi.ci_parity` = `koi run ci-check` (used where `koi` is not installed)
    raise SystemExit(main())
