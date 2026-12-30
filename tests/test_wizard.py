import builtins
import json
import subprocess
import sys

import pytest

from koi import cli, config as config_mod, doctor, paths, wizard
from koi.doctor import Check


@pytest.fixture(autouse=True)
def no_real_checks(monkeypatch):
    monkeypatch.setattr(doctor, "run_checks", lambda cfg: [Check("repo", True, "x")])
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)


def test_detect_verify(tmp_path):
    def mk(files):
        d = tmp_path / str(len(list(tmp_path.iterdir())))
        d.mkdir()
        for n, c in files.items():
            (d / n).write_text(c)
        return d

    assert wizard.detect_verify(mk({})) is None
    assert wizard.detect_verify(mk({"package.json": json.dumps({"scripts": {"test": "jest"}})})) == "npm test"
    assert wizard.detect_verify(mk({"package.json": "{}"})) is None
    assert wizard.detect_verify(mk({"pyproject.toml": ""})) == "python3 -m pytest -q"
    assert wizard.detect_verify(mk({"Makefile": "build:\n\tx\ntest:\n\ty\n"})) == "make test"
    assert wizard.detect_verify(mk({"go.mod": "module x"})) == "go test ./..."
    assert wizard.detect_verify(mk({"Cargo.toml": ""})) == "cargo test"


def test_detect_branch(repo):
    assert wizard.detect_branch(repo) == "main"
    subprocess.run(["git", "branch", "-m", "main", "trunk"], cwd=repo, check=True)
    assert wizard.detect_branch(repo) == "trunk"
    subprocess.run(["git", "branch", "master"], cwd=repo, check=True)
    assert wizard.detect_branch(repo) == "master"


def test_ask_defaults_and_cancel():
    assert wizard.ask("Q", "d", lambda p: "") == "d"
    assert wizard.ask("Q", "d", lambda p: " x ") == "x"
    assert wizard.ask_yes_no("Q", False, lambda p: "") is False
    assert wizard.ask_yes_no("Q", False, lambda p: "y") is True

    def eof(p):
        raise EOFError

    with pytest.raises(SystemExit) as e:
        wizard.ask("Q", "d", eof)
    assert e.value.code == 130


def test_next_steps(cfg):
    checks = [Check("credentials (CLAUDE_CODE_OAUTH_TOKEN)", False, "missing", tool="claude", need="login"),
              Check("agent image", False, "x", "run `koi system image build`"),
              Check("remote", False, "x", required=False)]
    text = "\n".join(wizard.next_steps(cfg, checks, False))
    assert "setup-token" in text and "koi system image build" in text and "git remote add" in text
    assert "koi up -d" in text and "koi idea" in text and "localhost:7777" in text
    assert text.startswith("1. ")
    ok = wizard.next_steps(cfg, [Check("repo", True)], True)
    assert ok[0] == "All set." and "koi up -d" not in "\n".join(ok)


def test_init_yes(repo, capsys):
    (repo / "go.mod").write_text("module x")
    subprocess.run(["git", "branch", "-m", "main", "trunk"], cwd=repo, check=True)
    assert cli.main(["init", str(repo), "--yes"]) == 0
    out = capsys.readouterr().out
    assert "NEXT STEPS" in out and "koi up -d" in out
    text = paths.project_config(config_mod.projects()[0]).read_text()
    assert "release_branch: trunk" in text and "work_branch: koi/dev" in text and "go test" in text


def test_init_interactive(repo, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["", "", "y", "make test", "local"])  # the first one: the AI tool
    prompts = []

    def fake(p):
        prompts.append(p)
        return next(answers)

    monkeypatch.setattr(builtins, "input", fake)
    assert cli.main(["init", str(repo), "--branch", "main"]) == 0
    assert len(prompts) == 5
    text = paths.project_config(config_mod.projects()[0]).read_text()
    assert "auto_merge: true" in text and "make test" in text and "kind: local" in text


def test_init_flags_not_asked_and_cancel(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    asked = []

    def eof(p):
        asked.append(p)
        raise EOFError

    monkeypatch.setattr(builtins, "input", eof)
    with pytest.raises(SystemExit):
        cli.main(["init", str(repo), "--name", "a", "--auto-merge", "--verify", "x", "--runner", "local", "--tool", "claude"])
    assert len(asked) == 1 and "branch" in asked[0].lower()
    assert config_mod.projects() == []


def test_non_tty_never_prompts(repo, monkeypatch):
    monkeypatch.setattr(builtins, "input", lambda p: pytest.fail("prompted"))
    assert cli.main(["create", "project", "--repo", str(repo)]) == 0
