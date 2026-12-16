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
    res = cp.run(tmp_path, info=info, runner=fake)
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
    assert cp.run(tmp_path, info=info, runner=Fake(lambda c: c[-1] == "pytest -q")).code == 1
    res = cp.run(tmp_path, info=info, runner=Fake(lambda c: c[-1] == "pip install x"))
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
                 [sys.executable, "-c", "import sys; from koi.cli import main; sys.exit(main())", "ci-check", "--repo", str(tmp_path)]):
        r = subprocess.run(argv, capture_output=True, text=True, cwd=ROOT,
                           env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT / "src"), "HOME": str(tmp_path)})
        assert r.returncode == 1 and "not clean" in r.stdout, r.stderr
