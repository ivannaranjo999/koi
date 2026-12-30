"""What kind of project a repository is, what setup writes for it, and that setup leaves the repository alone."""
import os
import subprocess
import time
from pathlib import Path

import pytest

from conftest import git
from koi import cli, config as config_mod, doctor, paths, project_kind, projects
from koi.doctor import Check
from koi.kai import setup

ANSWER = "existing project: small changes only"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(doctor, "run_checks", lambda cfg: [Check("repo", True, "x")])
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)


def make(folder: Path, days: int = 0, commits: int = 1, files=("app.py",), subject: str = "start") -> Path:
    """A repository whose first commit is `days` old."""
    folder.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=folder)
    git("config", "user.name", "t", cwd=folder)
    git("config", "user.email", "t@t", cwd=folder)
    for f in files:
        (folder / f).write_text("x\n")
    git("add", "-A", cwd=folder)
    when = f"{int(time.time()) - days * 86400 - 60} +0000"
    subprocess.run(["git", "commit", "-q", "-m", subject], cwd=folder, check=True,
                   env={**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
    for i in range(commits - 1):
        git("commit", "-q", "--allow-empty", "-m", f"c{i}", cwd=folder)
    return folder


def everything(repo: Path) -> tuple:
    """Commits, status, branches and every file outside .git with its bytes."""
    return (git("log", "--all", "--format=%H %D", cwd=repo), git("status", "--porcelain=v2", "--branch", cwd=repo),
            git("branch", "-a", cwd=repo), git("stash", "list", cwd=repo),
            {str(p.relative_to(repo)): p.read_bytes() for p in sorted(repo.rglob("*"))
             if p.is_file() and ".git" not in p.relative_to(repo).parts})


# ------------------------------------------------------------------ the guess
@pytest.mark.parametrize("made, existing", [
    ({"days": 30}, True), ({"days": 29}, False), ({"commits": 20}, True), ({"commits": 19}, False),
    ({"days": 400, "commits": 25, "files": ("README.md", "LICENSE", ".gitignore")}, False),
    ({"days": 400, "commits": 25, "subject": project_kind.START_SUBJECT}, False)])
def test_look(tmp_path, made, existing):
    assert project_kind.look(make(tmp_path / "r", **made)).existing is existing


def test_koi_itself_is_never_existing(tmp_path, monkeypatch):
    r = make(tmp_path / "r", days=400, files=("pyproject.toml",))
    assert project_kind.look(r).existing
    (r / "pyproject.toml").write_text('[project]\nname = "koi-factory"\n')
    assert not project_kind.look(r).existing
    (r / "pyproject.toml").write_text("not toml [")
    assert project_kind.look(r).existing
    monkeypatch.setattr(project_kind, "runs_from", lambda repo: True)
    assert not project_kind.look(r).existing


def test_a_new_project_is_never_existing(tmp_path):
    projects.new_project("fresh", root=tmp_path / "root")
    assert project_kind.look(tmp_path / "root/fresh").koi_made
    assert not project_kind.small(config_mod.load("fresh"))


def test_a_shallow_clone_has_a_longer_history(tmp_path):
    r = make(tmp_path / "r", commits=3)
    git("clone", "-q", "--depth", "1", r.as_uri(), str(tmp_path / "s"), cwd=tmp_path)
    assert not project_kind.look(r).existing and project_kind.look(tmp_path / "s").existing


def broken(folder: Path) -> Path:
    make(folder, days=400)
    (folder / ".git/HEAD").write_text("garbage\n")
    return folder


def test_git_errors_do_not_stop_setup_or_touch_the_repository(tmp_path, monkeypatch):
    r = broken(tmp_path / "r")
    assert project_kind.look(r) == project_kind.Look() and project_kind.has_commits(r) is None
    assert cli.main(["init", str(r), "--yes"]) == 0
    assert not project_kind.small(config_mod.load("r")) and sorted(p.name for p in r.iterdir()) == [".git", "app.py"]
    (r / "app.py").unlink()  # a folder without files that git cannot read is not an empty repository
    assert not project_kind.is_blank(r)
    monkeypatch.setenv("PATH", "")  # no git at all
    assert project_kind.look(tmp_path) == project_kind.Look()


# ------------------------------------------------------------------ setup
@pytest.mark.parametrize("command", [["init"], ["create", "project", "--repo"]])
@pytest.mark.parametrize("days", [0, 400])
@pytest.mark.parametrize("dirty", [False, True])
def test_setup_leaves_the_repository_as_it_is(tmp_path, capsys, command, days, dirty):
    r = make(tmp_path / "r", days=days, files=("app.py", "CHANGELOG.md"))
    if dirty:
        (r / "app.py").write_text("changed\n")
        (r / "staged.py").write_text("s\n")
        git("add", "staged.py", cwd=r)
        (r / "new.py").write_text("n\n")
    before = everything(r)
    assert cli.main([*command, str(r), "--yes"]) == 0
    assert everything(r) == before
    out = capsys.readouterr().out
    assert (ANSWER in out) is (days == 400) and ("koi -p r set config code.small_changes --default" in out) is (days == 400)
    cfg = config_mod.load("r")
    assert project_kind.small(cfg) is (days == 400)
    assert cfg.auto_ideas.enabled is cfg.architecture_review.enabled is (days == 0)


@pytest.mark.parametrize("name", ["app.py", "README.md"])
def test_files_without_commits_are_for_the_human_to_commit(tmp_path, capsys, name):
    r = tmp_path / "r"
    r.mkdir()
    git("init", "-q", "-b", "main", cwd=r)
    (r / name).write_text("x")
    assert cli.main(["init", str(r), "--yes"]) == 0
    assert git("rev-list", "--all", "--count", cwd=r) == "0" and [p.name for p in r.iterdir() if p.name != ".git"] == [name]
    assert project_kind.NOT_COMMITTED in capsys.readouterr().out
    assert project_kind.NOT_COMMITTED in setup.opening_prompt("r", r)


def test_commits_on_another_branch_are_commits(tmp_path):
    r = make(tmp_path / "r")
    git("checkout", "-q", "--orphan", "empty", cwd=r)
    git("rm", "-rfq", ".", cwd=r)
    assert not project_kind.is_blank(r)


def test_an_empty_repository_gets_its_first_commit(tmp_path, capsys):
    r = tmp_path / "r"
    r.mkdir()
    git("init", "-q", "-b", "main", cwd=r)
    assert cli.main(["init", str(r), "--yes"]) == 0
    assert git("ls-tree", "--name-only", "main", cwd=r) == ".gitattributes"
    out = capsys.readouterr().out
    assert "changes only" not in out and project_kind.NOT_COMMITTED not in out


# ------------------------------------------------------------------ --changes and the config
def test_changes_overrules_the_guess(tmp_path, capsys):
    old, young = make(tmp_path / "old", days=400), make(tmp_path / "young")
    assert cli.main(["init", str(old), "--yes", "--changes", "normal"]) == 0
    assert "normal project: changes of any size" in capsys.readouterr().out
    assert cli.main(["create", "project", "--repo", str(young), "--yes", "--changes", "small"]) == 0
    assert ANSWER in capsys.readouterr().out
    for name, small in (("old", False), ("young", True)):
        cfg = config_mod.load(name)
        assert (project_kind.small(cfg), cfg.auto_ideas.enabled, cfg.architecture_review.enabled) == (
            small, not small, not small)
        assert cli.main(["get", "project", name]) == 0
        table = capsys.readouterr().out.splitlines()
        assert "CHANGES" in table[0] and f" {'small' if small else 'normal'} " in table[1]
    assert cli.main(["describe", "project", "young"]) == 0
    assert ANSWER in capsys.readouterr().out


def test_normal_beats_a_machine_wide_small(tmp_path):
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text("defaults:\n  code: {small_changes: true}\n")
    assert cli.main(["init", str(make(tmp_path / "r")), "--yes", "--changes", "normal"]) == 0
    assert not project_kind.small(config_mod.load("r"))


def test_changes_is_only_for_a_repository_you_have(capsys):
    with pytest.raises(SystemExit):
        cli.main(["create", "project", "fresh", "--changes", "small"])
    assert "--changes needs --repo PATH" in capsys.readouterr().err


def test_the_hint_undoes_every_value(tmp_path):
    assert cli.main(["init", str(make(tmp_path / "r", days=400)), "--yes"]) == 0
    hint = project_kind.change_hint(config_mod.load("r"))
    for key in project_kind.settings(project_kind.SMALL):
        assert key in hint
        assert cli.main(["-p", "r", "set", "config", key, "--default"]) == 0
    cfg = config_mod.load("r")
    assert not project_kind.small(cfg) and cfg.auto_ideas.enabled and cfg.architecture_review.enabled


def test_a_config_without_the_key_is_normal(repo):
    projects.init_project(repo, "demo")
    assert "\ncode:" not in paths.project_config("demo").read_text()
    cfg = config_mod.load("demo")
    assert not project_kind.small(cfg) and cfg.auto_ideas.enabled and cfg.architecture_review.enabled


def test_kai_is_told_not_to_modernise(tmp_path):
    r = make(tmp_path / "r", days=400)
    text = setup.opening_prompt("r", r, small=ANSWER)
    assert ANSWER in text and "do not propose to modernise" in text
    assert "modernise" not in setup.opening_prompt("r", r)
