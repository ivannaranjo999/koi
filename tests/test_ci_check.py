import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ci_check", ROOT / "scripts" / "ci_check.py")
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)


def git(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def make_repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "a@b.c")
    git(tmp_path, "config", "user.name", "a")
    (tmp_path / "f").write_text("x")
    git(tmp_path, "add", "f")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_parse_real_workflow():
    cmd, cfg = ci.parse_workflow(ROOT / ".github" / "workflows")
    assert "pytest" in cmd and "pip install" not in cmd
    assert any("user.email" in c for c in cfg)


def test_parse_fallback(tmp_path):
    assert ci.parse_workflow(tmp_path) == (ci.DEFAULT_PYTEST, [])


def test_dirty_detection(tmp_path):
    make_repo(tmp_path)
    assert ci.dirty_files(tmp_path) == []
    (tmp_path / "new.py").write_text("")
    assert len(ci.dirty_files(tmp_path)) == 1
    assert ci.main(["--repo", str(tmp_path)]) == 1


def test_env_scrubbed(tmp_path):
    base = {"PATH": "/bin", "PYTHONPATH": "src", "KOI_X": "1", "GIT_DIR": "x", "HOME": "/root"}
    env = ci.scrubbed_env(tmp_path, base)
    assert env["HOME"] == str(tmp_path) and env["PATH"] == "/bin"
    assert not {"PYTHONPATH", "KOI_X", "GIT_DIR"} & set(env)


class R:
    def __init__(self, code):
        self.returncode, self.stdout, self.stderr = code, "", ""


def test_interpreter_results(tmp_path):
    def fake(code_for):
        return lambda cmd, cwd, env: R(code_for(cmd))
    ok = ci.check_interpreter("python3", tmp_path, tmp_path, "python -m pytest -q", {}, fake(lambda c: 0))
    assert ok[0] == 0
    bad = ci.check_interpreter("python3", tmp_path, tmp_path, "python -m pytest -q", {},
                               fake(lambda c: 1 if "pytest" in c else 0))
    assert bad[0] == 1
    inst = ci.check_interpreter("python3", tmp_path, tmp_path, "python -m pytest -q", {},
                                fake(lambda c: 1 if "pip" in c else 0))
    assert inst[0] == 3


def test_main_exit_codes(tmp_path):
    make_repo(tmp_path)
    seen = []

    def fake(cmd, cwd, env):
        seen.append(cmd)
        return R(0)
    assert ci.main(["--repo", str(tmp_path), "--python", "python3"], runner=fake) == 0
    assert any("pip" in c for c in seen[1]) or any("pip" in c for c in seen[0])
    assert ci.main(["--repo", str(tmp_path), "--python", "nonexistent-py"], runner=fake) == 1
    assert ci.main(["--repo", str(tmp_path), "--python", "python3"], runner=lambda c, d, e: R(1 if "pip" in c else 0)) == 3
