import json
import subprocess
from types import SimpleNamespace

import pytest

from koi import cli, detect, doctor, paths, prompts
from koi.doctor import Check


def _git(d, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=d, check=True, capture_output=True)


def mk(tmp_path, files=None, remote=None, branches=()):
    d = tmp_path / f"r{len(list(tmp_path.iterdir()))}"
    d.mkdir()
    _git(d, "init", "-q", "-b", "main")
    for n, c in (files or {}).items():
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_text(c)
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "--allow-empty", "-m", "x")
    for b in branches:
        _git(d, "branch", b)
    if remote:
        _git(d, "remote", "add", "origin", remote)
    return d


def fake_which(*present):
    return lambda n: f"/usr/bin/{n}" if n in present else None


def ok_run(code=0):
    real = subprocess.run

    def run(cmd, **kw):
        if cmd[0] == "docker":
            return SimpleNamespace(returncode=code, stdout="")
        return real(cmd, **kw)
    return run


def d_of(repo, which=(), code=0):
    return detect.detect(repo, fake_which(*which), ok_run(code))


@pytest.mark.parametrize("files,cmd,src", [
    ({".github/workflows/ci.yml": "jobs:\n  t:\n    steps:\n      - run: pip install -e .\n      - run: pytest -q\n"},
     "pytest -q", ".github/workflows/ci.yml"),
    ({".gitlab-ci.yml": "test:\n  script:\n    - npm ci\n    - npm test\n"}, "npm test", ".gitlab-ci.yml"),
    ({"Makefile": "build:\n\tx\ntest:\n\ty\n"}, "make test", "Makefile"),
    ({"package.json": json.dumps({"scripts": {"test": "jest"}})}, "npm test", "package.json"),
    ({"pyproject.toml": ""}, "python3 -m pytest -q", "pyproject.toml"),
    ({"Cargo.toml": ""}, "cargo test", "Cargo.toml"),
    ({"go.mod": "module x"}, "go test ./...", "go.mod"),
])
def test_verify_sources(tmp_path, files, cmd, src):
    d = d_of(mk(tmp_path, files))
    assert d.verify_command == cmd and src in d.verify_source


def test_ci_wins_over_makefile(tmp_path):
    d = d_of(mk(tmp_path, {"Makefile": "test:\n\tx\n", ".github/workflows/a.yaml":
                           "jobs:\n  t:\n    steps:\n      - run: go test ./...\n"}))
    assert d.verify_command == "go test ./..." and "workflows" in d.verify_source


def _steps(*lines):
    return "jobs:\n  t:\n    steps:\n      - run: |\n" + "".join(f"          {ln}\n" for ln in lines)


@pytest.mark.parametrize("lines,cmd", [
    (["pip install -e '.[dev]'", "pytest -q"], "pytest -q"),
    (["python -m pip install tox && tox -e py"], "tox -e py"),
    (["# pytest later", "pytest --version", "pytest -q \\", "  --maxfail=1"], "pytest -q --maxfail=1"),
    (["if command -v pytest; then pytest -x; fi"], "pytest -x"),
])
def test_multi_line_run_block(tmp_path, lines, cmd):
    repo = mk(tmp_path, {".github/workflows/ci.yml": _steps(*lines)})
    assert detect.detect_verify_source(repo) == (cmd, "from .github/workflows/ci.yml")


def test_ci_source_is_the_file_with_the_test(tmp_path):
    repo = mk(tmp_path, {".github/workflows/a.yml": _steps("pip install build", "python -m build"),
                         ".github/workflows/b.yml": _steps("npm ci", "npm test")})
    assert detect.detect_verify_source(repo) == ("npm test", "from .github/workflows/b.yml")


def test_ci_without_tests_falls_back(tmp_path):
    repo = mk(tmp_path, {".github/workflows/a.yml": _steps("pip install pytest"), "go.mod": "module x"})
    assert detect.detect_verify_source(repo) == ("go test ./...", "from go.mod")


def test_gitlab_block_script_and_custom_tags(tmp_path):
    repo = mk(tmp_path, {".gitlab-ci.yml": "test:\n  before_script:\n    - !reference [.setup, script]\n"
                                           "  script:\n    - |\n      pip install .\n      pytest -q\n"})
    assert detect.detect_verify_source(repo) == ("pytest -q", "from .gitlab-ci.yml")


@pytest.mark.parametrize("url,host", [
    ("https://github.com/a/b.git", "github"), ("git@gitlab.com:a/b.git", "gitlab"),
    ("https://gitea.example.org/a/b", "gitea"), ("ssh://git@example.com/a/b", "other"), (None, "none")])
def test_hosts(tmp_path, url, host):
    d = d_of(mk(tmp_path, remote=url))
    assert d.git_host == host
    assert d.issue_tracker == (host if host in ("github", "gitlab") else None)


def test_branches(tmp_path):
    assert d_of(mk(tmp_path, branches=["dev"])).work_branch == "dev"
    assert d_of(mk(tmp_path, branches=["develop"])).work_branch == "develop"
    r = mk(tmp_path)
    _git(r, "branch", "-m", "main", "master")
    d = d_of(r)
    assert d.base_branch == "master" and d.work_branch is None


def test_rules_tools_docker(tmp_path):
    r = mk(tmp_path, {"AGENTS.md": "", "CHANGELOG.md": "", "docs/a.md": ""})
    d = d_of(r, which=("claude", "codex", "docker"))
    assert d.rules_files == ["AGENTS.md", "CHANGELOG.md", "docs/"]
    assert d.ai_clis == ["claude", "codex"] and d.default_tool == "claude"
    assert d.docker and d.runner == "docker"
    d = d_of(r, which=("docker",), code=1)
    assert not d.docker and d.runner == "local"
    d = d_of(r)
    assert d.runner == "local" and d.ai_clis == [] and d.to_dict()["runner"] == "local"


def test_empty_repo(tmp_path):
    r = tmp_path / "e"
    r.mkdir()
    _git(r, "init", "-q")
    d = d_of(r)
    assert d.verify_command is None and d.git_host == "none" and d.work_branch is None
    detect.summary_lines(d)


@pytest.fixture
def no_docker(monkeypatch):
    monkeypatch.setattr(doctor, "run_checks", lambda cfg: [Check("repo", True, "x")])
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    real = detect.detect
    monkeypatch.setattr(detect, "detect", lambda repo: real(repo, fake_which(), ok_run(1)))


def _cfg_text(name):
    return paths.project_config(name).read_text()


def test_add_project_nothing_detected(tmp_path, no_docker, capsys):
    r = mk(tmp_path)
    assert cli.main(["init", str(r), "--yes", "--name", "p1"]) == 0
    out = capsys.readouterr().out
    assert "Detected:" in out and "without isolation" in out
    txt = _cfg_text("p1")
    assert "kind: local" in txt and "release_branch: main" in txt


def test_add_project_detected_and_flags_win(tmp_path, no_docker):
    r = mk(tmp_path, {"Cargo.toml": ""}, branches=["develop"])
    assert cli.main(["init", str(r), "--yes", "--name", "p2"]) == 0
    txt = _cfg_text("p2")
    assert "cargo test" in txt and "develop" in txt
    r = mk(tmp_path, {"Cargo.toml": ""})
    assert cli.main(["init", str(r), "--yes", "--name", "p3", "--verify", "make x", "--runner", "docker"]) == 0
    txt = _cfg_text("p3")
    assert "make x" in txt and "kind: docker" in txt


def test_prompt_rules_line():
    a = dict(role="programmer", ticket_id="T-1", root="/w", handoffs=[], has_summary=True, branch="b", has_diff=False)
    assert "Follow the project's rules" not in prompts.user_prompt(**a)
    assert "- Follow the project's rules in: AGENTS.md, CLAUDE.md" in prompts.user_prompt(
        **a, rules_files=["AGENTS.md", "CLAUDE.md"])


def _interactive(monkeypatch, answers):
    import builtins
    import sys

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    asked = []
    it = iter(answers)

    def fake(p=""):
        asked.append(p)
        return next(it)
    monkeypatch.setattr(builtins, "input", fake)
    return asked


def test_add_project_interactive_defaults_from_detection(tmp_path, no_docker, monkeypatch, capsys):
    r = mk(tmp_path, {"Cargo.toml": ""})
    asked = _interactive(monkeypatch, ["", "p4", "n", "", "", ""])  # Enter accepts every detected default
    assert cli.main(["init", str(r)]) == 0
    test_q = next(p for p in asked if p.startswith("Test command"))
    runner_q = next(p for p in asked if p.startswith("Runner"))
    assert "[cargo test]" in test_q and "[local]" in runner_q
    assert "without isolation" in capsys.readouterr().out
    txt = _cfg_text("p4")
    assert "cargo test" in txt and "kind: local" in txt


def test_add_project_interactive_docker_default_and_override(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "run_checks", lambda cfg: [Check("repo", True, "x")])
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    real = detect.detect
    monkeypatch.setattr(detect, "detect", lambda repo: real(repo, fake_which("docker"), ok_run(0)))
    r = mk(tmp_path)
    asked = _interactive(monkeypatch, ["", "p5", "n", "", "", ""])
    assert cli.main(["init", str(r)]) == 0
    assert "[docker]" in next(p for p in asked if p.startswith("Runner"))
    assert "kind: docker" in _cfg_text("p5")
    # Docker missing: local is suggested, but the user may still choose docker.
    monkeypatch.setattr(detect, "detect", lambda repo: real(repo, fake_which(), ok_run(1)))
    r = mk(tmp_path)
    _interactive(monkeypatch, ["", "p6", "n", "", "", "docker"])
    assert cli.main(["init", str(r)]) == 0
    assert "kind: docker" in _cfg_text("p6")
