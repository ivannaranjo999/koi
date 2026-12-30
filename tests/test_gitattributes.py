"""CHANGELOG.md union merges, project setup and conflict counting."""
import subprocess
from pathlib import Path

from conftest import git
from koi import gitmerge, projects
from test_engine import make_engine, happy_agent

LOG = "# Changelog\n\n## Unreleased\n\n- old\n"


def _repo(tmp_path, attrs=True, name="r"):
    r = tmp_path / name
    r.mkdir()
    git("init", "-q", "-b", "main", cwd=r)
    git("config", "user.name", "t", cwd=r)
    git("config", "user.email", "t@t", cwd=r)
    (r / "CHANGELOG.md").write_text(LOG)
    if attrs:
        (r / ".gitattributes").write_text("CHANGELOG.md merge=union\n")
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "base", cwd=r)
    return r


def _branch(r, name, line, extra=None):
    git("checkout", "-q", "-b", name, "main", cwd=r)
    p = r / "CHANGELOG.md"
    p.write_text(p.read_text().replace("## Unreleased\n\n", f"## Unreleased\n\n- {line}\n"))
    if extra:
        (r / extra[0]).write_text(extra[1])
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", name, cwd=r)
    git("checkout", "-q", "main", cwd=r)


def test_repo_has_union_attribute():
    root = Path(__file__).resolve().parent.parent
    assert "CHANGELOG.md merge=union" in (root / ".gitattributes").read_text().splitlines()


def test_two_branches_adding_unreleased_lines_merge_cleanly(tmp_path):
    r = _repo(tmp_path)
    _branch(r, "a", "from a")
    _branch(r, "b", "from b")
    git("merge", "-q", "--no-ff", "-m", "a", "a", cwd=r)
    git("merge", "-q", "--no-ff", "-m", "b", "b", cwd=r)
    text = (r / "CHANGELOG.md").read_text()
    assert "from a" in text and "from b" in text and "<<<<" not in text


def test_changelog_only_conflict_is_auto_resolved_without_attributes(tmp_path):
    r = _repo(tmp_path, attrs=False)
    _branch(r, "a", "from a")
    _branch(r, "b", "from b")
    git("merge", "-q", "--no-ff", "-m", "a", "a", cwd=r)
    assert gitmerge.merges_cleanly(r, "b", "main") is True
    ok, sha = gitmerge.merge_in_workspace(r, tmp_path / "ws", "main", "b", "T-1: b")
    assert ok, sha
    text = git("show", f"{sha}:CHANGELOG.md", cwd=tmp_path / "ws")
    assert "from a" in text and "from b" in text and "<<<<" not in text
    assert git("log", "-1", "--format=%s", cwd=tmp_path / "ws") == "T-1: b"


def test_other_conflicts_are_not_auto_resolved(tmp_path):
    r = _repo(tmp_path, attrs=False)
    (r / "f.py").write_text("x\n")
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "f", cwd=r)
    _branch(r, "a", "from a", ("f.py", "a\n"))
    _branch(r, "b", "from b", ("f.py", "b\n"))
    git("merge", "-q", "--no-ff", "-m", "a", "a", cwd=r)
    assert gitmerge.merges_cleanly(r, "b", "main") is False
    ok, info = gitmerge.merge_in_workspace(r, tmp_path / "ws", "main", "b", "T-1: b")
    assert not ok and "f.py" in info


def test_conflicts_do_not_count_as_bounces_and_hit_their_own_limit(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("C", status="ready_to_merge")
    e.board.update(t.id, bounces=1)
    for i in (1, 2):
        e._conflict(e.board.get(t.id), "merge conflict")
        t = e.board.get(t.id)
        assert t.status == "in_progress" and t.meta["conflicts"] == i and t.meta["bounces"] == 1
    e._conflict(t, "merge conflict")
    t = e.board.get(t.id)
    assert t.status == "needs_human" and t.meta["conflicts"] == 3 and t.meta["bounces"] == 1


def test_init_adds_union_line_once_and_keeps_content(tmp_path):
    r = _repo(tmp_path, attrs=False)
    (r / ".gitattributes").write_text("*.png binary")
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "attrs", cwd=r)
    (r / "staged.txt").write_text("s\n")
    git("add", "staged.txt", cwd=r)
    assert projects.ensure_union_changelog(r) is True
    assert (r / ".gitattributes").read_text() == "*.png binary\nCHANGELOG.md merge=union\n"
    assert "union driver" in git("log", "-1", "--format=%s", cwd=r)
    assert "staged.txt" not in git("show", "--name-only", "--format=", "HEAD", cwd=r)
    assert projects.ensure_union_changelog(r) is False
    assert git("rev-list", "--count", "HEAD", cwd=r) == "3"


def test_init_survives_failed_commit(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    git("init", "-q", "-b", "main", cwd=r)
    hook = r / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    projects.init_project(r, "hooked")
    assert git("rev-list", "--all", "--count", cwd=r) == "0"


def test_init_leaves_a_repository_with_commits_alone(tmp_path):
    r = _repo(tmp_path, attrs=False)
    before = git("rev-parse", "HEAD", cwd=r)
    projects.init_project(r, "kept")
    assert git("rev-parse", "HEAD", cwd=r) == before and not (r / ".gitattributes").exists()


def test_new_project_has_attribute_in_first_commit(tmp_path):
    pdir = projects.new_project("fresh", root=tmp_path / "root")
    repo = tmp_path / "root" / "fresh"
    assert (repo / ".gitattributes").read_text() == "CHANGELOG.md merge=union\n"
    assert git("rev-list", "--count", "HEAD", cwd=repo) == "1"
