import pytest

from conftest import git
from koi import gitmerge, release as rel
from koi.board import Board
from koi.config import GitConfig


def test_next_patch():
    assert rel.next_patch("v1.4.2") == "v1.4.3"
    assert rel.next_patch("v1.4") == "v1.4.1"
    assert rel.next_patch("1.4.2") == "1.4.3"
    with pytest.raises(rel.ReleaseError):
        rel.next_patch("nope")


def test_hotfix_flag_roundtrip(tmp_path):
    b = Board(tmp_path / "board")
    old = b.create("plain")
    hot = b.create("urgent", hotfix=True)
    assert old.hotfix is False and "hotfix" not in old.meta
    t = b.get(hot.id)
    assert t.hotfix is True
    assert b.get(old.id).hotfix is False


def test_branch_base():
    g = GitConfig(work_branch="koi/dev", release_branch="main")
    assert gitmerge.branch_base(g, True) == "main"
    assert gitmerge.branch_base(g) == "koi/dev"


def _setup(repo):
    git("checkout", "-q", "-b", "koi/dev", cwd=repo)
    (repo / "dev.txt").write_text("dev\n")
    git("add", ".", cwd=repo); git("commit", "-q", "-m", "dev", cwd=repo)
    git("checkout", "-q", "main", cwd=repo)
    git("checkout", "-q", "-b", "hot", cwd=repo)
    (repo / "fix.txt").write_text("fix\n")
    git("add", ".", cwd=repo); git("commit", "-q", "-m", "fix", cwd=repo)
    git("checkout", "-q", "main", cwd=repo)


def test_hotfix_merge_and_back(repo, tmp_path):
    _setup(repo)
    ok, sha = gitmerge.merge_in_workspace(repo, tmp_path / "ws1", "refs/heads/main", "hot", "T-1: hotfix")
    assert ok
    git("fetch", "-q", str(tmp_path / "ws1"), "+HEAD:refs/heads/main2", cwd=repo)
    git("update-ref", "refs/heads/main", sha, cwd=repo)
    assert (git("show", "main:fix.txt", cwd=repo)) == "fix"
    ok, sha = gitmerge.merge_back(repo, tmp_path / "ws2", "main", "koi/dev")
    assert ok
    git("fetch", "-q", str(tmp_path / "ws2"), "+HEAD:refs/heads/koi/dev", cwd=repo)
    assert git("show", "koi/dev:fix.txt", cwd=repo) == "fix"
    assert git("show", "koi/dev:dev.txt", cwd=repo) == "dev"


def test_merge_back_conflict_reported(repo, tmp_path):
    git("checkout", "-q", "-b", "koi/dev", cwd=repo)
    (repo / "README.md").write_text("dev side\n")
    git("commit", "-qam", "dev", cwd=repo)
    git("checkout", "-q", "main", cwd=repo)
    (repo / "README.md").write_text("main side\n")
    git("commit", "-qam", "main", cwd=repo)
    ws = tmp_path / "ws"
    ok, msg = gitmerge.merge_back(repo, ws, "main", "koi/dev")
    assert not ok and "README.md" in msg
    assert not gitmerge.merging(ws)
    assert git("status", "--porcelain", cwd=ws) == ""
