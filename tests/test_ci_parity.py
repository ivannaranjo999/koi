import subprocess
import sys
from pathlib import Path

from koi import ci_parity as cp
from koi.ci import CiInfo

ROOT = Path(__file__).resolve().parent.parent
CUR = f"{sys.version_info.major}.{sys.version_info.minor}"


def git(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def make_repo(tmp_path, files=None):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "a@b.c")
    git(tmp_path, "config", "user.name", "a")
    for name, text in (files or {"f": "x"}).items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


class R:
    def __init__(self, code=0):
        self.returncode, self.stdout, self.stderr = code, "", ""


class Fake:
    def __init__(self, fail=lambda cmd: False):
        self.calls, self.fail = [], fail

    def __call__(self, cmd, cwd, env):
        self.calls.append((list(cmd), env))
        return R(1 if self.fail(cmd) else 0)


def test_dirty_tree_refused(tmp_path):
    make_repo(tmp_path)
    (tmp_path / "new.py").write_text("")
    res = cp.run(tmp_path, runner=Fake())
    assert res.code == 1 and "not clean" in res.output


def test_env_scrubbed(tmp_path):
    base = {"PATH": "/bin", "PYTHONPATH": "src", "KOI_X": "1", "ANTHROPIC_API_KEY": "k", "HOME": "/root"}
    env = cp.scrubbed_env(tmp_path, base)
    assert env["HOME"] == str(tmp_path) and env["PATH"] == "/bin"
    assert not {"PYTHONPATH", "KOI_X", "ANTHROPIC_API_KEY"} & set(env)


def test_child_env_has_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sekrit")
    monkeypatch.setenv("GITHUB_TOKEN", "sekrit")
    make_repo(tmp_path)
    fake = Fake()
    res = cp.run(tmp_path, info=CiInfo(test=["pytest -q"], runtimes={"python": [CUR]}, found=True), runner=fake)
    assert res.code == 0 and fake.calls
    for _, env in fake.calls:
        assert "sekrit" not in "".join(env.values())
        assert "ANTHROPIC_API_KEY" not in env and "GITHUB_TOKEN" not in env


def test_matrix_one_run_per_version_and_missing_is_exit_4(tmp_path, monkeypatch):
    make_repo(tmp_path)
    monkeypatch.setattr(cp.shutil, "which", lambda n: None)
    info = CiInfo(install=["pip install -e ."], test=["pytest -q"], runtimes={"python": [CUR, "2.6"]}, found=True)
    fake = Fake()
    res = cp.run(tmp_path, info=info, runner=fake, cpus=1)  # 1 CPU: commands run as written
    assert res.code == 4 and res.missing == ["python 2.6"]
    assert "python 2.6" in res.output and "MISSING" in res.output
    venvs = [c for c, _ in fake.calls if c[1:3] == ["-m", "venv"]]
    assert len(venvs) == 1
    assert [c[2] for c, _ in fake.calls if c[0] == "sh"] == ["pip install -e .", "pytest -q"]


def test_matrix_all_available(tmp_path, monkeypatch):
    make_repo(tmp_path)
    monkeypatch.setattr(cp.shutil, "which", lambda n: "/usr/bin/" + n)
    info = CiInfo(test=["pytest -q"], runtimes={"python": ["3.8", "3.9"]}, found=True)
    fake = Fake()
    res = cp.run(tmp_path, info=info, runner=fake)
    assert res.code == 0
    assert sorted(c[0] for c, _ in fake.calls if c[1:3] == ["-m", "venv"]) == ["/usr/bin/python3.8", "/usr/bin/python3.9"]
    assert res.covers == ["pytest -q"]


def test_test_failure_and_install_failure(tmp_path):
    make_repo(tmp_path)
    info = CiInfo(install=["pip install x"], test=["pytest -q"], runtimes={"python": [CUR]}, found=True)
    assert cp.run(tmp_path, info=info, runner=Fake(lambda c: c[-1] == "pytest -q"), cpus=1).code == 1
    res = cp.run(tmp_path, info=info, runner=Fake(lambda c: c[-1] == "pip install x"), cpus=1)
    assert res.code == 3 and res.covers == []


def test_no_ci_runs_verify_command_in_clean_clone(tmp_path):
    make_repo(tmp_path, {"package.json": '{"scripts": {"test": "jest"}}'})
    (tmp_path / "scratch").write_text("untracked is dirty")
    assert cp.run(tmp_path, runner=Fake()).code == 1
    (tmp_path / "scratch").unlink()
    seen = []

    def runner(cmd, cwd, env):
        seen.append((cmd, Path(cwd)))
        assert (Path(cwd) / "package.json").exists()
        return R()

    res = cp.run(tmp_path, runner=runner)
    assert res.code == 0 and res.covers
    assert seen and seen[-1][0][0] == "sh" and seen[-1][1] != tmp_path


def test_no_tests_found_fails(tmp_path):
    make_repo(tmp_path)
    assert cp.run(tmp_path, runner=Fake()).code == 1


def test_git_config_lines():
    lines = cp.git_config_lines(ROOT / ".github" / "workflows")
    assert any("user.email" in c for c in lines)


def test_wrapper_script_and_cli(tmp_path):
    make_repo(tmp_path)
    (tmp_path / "x").write_text("")
    for argv in ([sys.executable, str(ROOT / "scripts" / "ci_check.py"), "--repo", str(tmp_path)],
                 [sys.executable, "-c", "import sys; from koi.cli import main; sys.exit(main())", "system", "ci-check", "--repo", str(tmp_path)],
                 [sys.executable, "-m", "koi.ci_parity", "--repo", str(tmp_path)]):
        r = subprocess.run(argv, capture_output=True, text=True, cwd=ROOT,
                           env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT / "src"), "HOME": str(tmp_path)})
        assert r.returncode == 1 and "not clean" in r.stdout, r.stderr


def test_module_entry_point_runs_matrix(tmp_path):
    """`python -m koi.ci_parity` (used in the agent container) behaves like `koi system ci-check`: missing runtime = exit 4."""
    make_repo(tmp_path, {".github/workflows/ci.yml": (
        "jobs:\n  t:\n    strategy:\n      matrix:\n        python-version: ['%s', '2.6']\n"
        "    steps:\n      - uses: actions/setup-python@v5\n        with:\n          python-version: ${{ matrix.python-version }}\n"
        "      - run: python -m pytest --version || true\n" % CUR)})
    r = subprocess.run([sys.executable, "-m", "koi.ci_parity", "--repo", str(tmp_path)], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT / "src"), "HOME": str(tmp_path)}, timeout=300)
    assert r.returncode == 4, r.stdout + r.stderr
    assert f"python {CUR}" in r.stdout and "PASS" in r.stdout
    assert "python 2.6" in r.stdout and "MISSING" in r.stdout


def _fake_uv(monkeypatch, find_ok_after_install=True, install_rc=0, raise_timeout=False):
    calls, installed = [], []
    monkeypatch.setattr(cp.shutil, "which", lambda n: "/x/uv" if n == "uv" else None)

    def run(cmd, **kw):
        calls.append(cmd)
        assert kw.get("timeout")
        if raise_timeout:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        if cmd[2] == "install":
            installed.append(cmd[3])
            return subprocess.CompletedProcess(cmd, install_rc, "", "")
        ok = installed and find_ok_after_install
        return subprocess.CompletedProcess(cmd, 0 if ok else 2, f"/uv/py{cmd[3]}\n" if ok else "", "")

    monkeypatch.setattr(cp.subprocess, "run", run)
    return calls


def test_uv_installs_missing_python(monkeypatch):
    calls = _fake_uv(monkeypatch)
    assert cp._resolve_python("3.99") == "/uv/py3.99"
    assert [c[1:3] for c in calls] == [["python", "find"], ["python", "install"], ["python", "find"]]


def test_uv_failure_keeps_missing(monkeypatch):
    _fake_uv(monkeypatch, install_rc=1)
    assert cp._resolve_python("3.99") is None
    _fake_uv(monkeypatch, raise_timeout=True)
    assert cp._resolve_python("3.99") is None
    monkeypatch.setattr(cp.shutil, "which", lambda n: None)  # no uv at all
    assert cp._resolve_python("3.99") is None


def test_uv_resolves_matrix_version(tmp_path, monkeypatch):
    make_repo(tmp_path)
    info = CiInfo(test=["pytest -q"], runtimes={"python": [CUR, "3.99"]}, found=True)
    fake = Fake()
    monkeypatch.setattr(cp, "_uv_python", lambda v: f"/uv/py{v}")
    monkeypatch.setattr(cp.shutil, "which", lambda n: None)
    res = cp.run(tmp_path, info=info, runner=fake)
    assert res.code == 0, res.output
    assert "/uv/py3.99" in [c[0] for c, _ in fake.calls if c[1:3] == ["-m", "venv"]]


def test_versions_run_side_by_side_with_a_cpu_share(tmp_path, monkeypatch):
    import threading
    make_repo(tmp_path)
    monkeypatch.setattr(cp.shutil, "which", lambda n: "/usr/bin/" + n)
    info = CiInfo(test=["pytest -q", "python -m pytest -n auto tests/x"], runtimes={"python": ["3.8", "3.9"]},
                  found=True)
    both = threading.Barrier(2, timeout=5)  # each version's first test waits for the other: they must overlap
    seen, lock = [], threading.Lock()

    def runner(cmd, cwd, env):
        with lock:
            seen.append((list(cmd), str(cwd)))
        if cmd[0] == "sh" and "pytest -q" in cmd[2]:
            both.wait()
        return R(0)

    res = cp.run(tmp_path, info=info, runner=runner, cpus=8)
    assert res.code == 0 and res.covers == ["pytest -q", "python -m pytest -n auto tests/x"]
    tests = [c[2] for c, _ in seen if c[0] == "sh"]
    assert tests.count("if python3 -c 'import xdist' 2>/dev/null; then pytest -q -n 4; else pytest -q; fi") == 2
    assert tests.count("python -m pytest -n 4 tests/x") == 2  # -n auto would count the whole machine twice
    assert len({cwd for c, cwd in seen if c[0] == "sh"}) == 2  # one clone per version
    out = res.output
    assert "side by side, 4 CPU(s) each" in out and out.index("== python 3.8") < out.index("== python 3.9")


def test_cpus_flag(tmp_path, monkeypatch):
    seen = {}

    def fake_run(repo, ref, runner, pythons, cpus):
        seen["cpus"] = cpus
        return cp.Result()

    monkeypatch.setattr(cp, "run", fake_run)
    cp.main(["--repo", str(tmp_path), "--cpus", "6"])
    assert seen["cpus"] == 6
