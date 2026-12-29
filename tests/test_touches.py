import pytest

from conftest import git
from koi import gitmerge
from koi.engine_parts.common import touches_overlap


def test_overlap_rules():
    assert touches_overlap(["src/*.py"], ["src/a.py"])
    assert touches_overlap(["src/a.py"], ["src/*.py"])
    assert touches_overlap(["src/koi"], ["src/koi/engine.py"])
    assert touches_overlap(["./src/koi/"], ["src/koi/engine.py"])
    assert not touches_overlap(["src/a.py"], ["docs/*.md"])
    assert not touches_overlap(["src/koi"], ["src/koi2/x.py"])
    assert not touches_overlap([], ["src/a.py"])
    assert not touches_overlap(["src/a.py"], [])


def test_merges_cleanly_with_real_branches(repo):
    (repo / "f.txt").write_text("one\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "f", cwd=repo)
    if gitmerge.merges_cleanly(repo, "main", "refs/heads/main") is None:
        pytest.skip("git merge-tree --write-tree needs git >= 2.38")
    git("checkout", "-q", "-b", "clean", cwd=repo)
    (repo / "g.txt").write_text("g\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "g", cwd=repo)
    git("checkout", "-q", "-b", "clash", "main", cwd=repo)
    (repo / "f.txt").write_text("two\n")
    git("commit", "-q", "-am", "clash", cwd=repo)
    git("checkout", "-q", "main", cwd=repo)
    (repo / "f.txt").write_text("three\n")
    git("commit", "-q", "-am", "main", cwd=repo)
    assert gitmerge.merges_cleanly(repo, "clean", "refs/heads/main") is True
    assert gitmerge.merges_cleanly(repo, "clash", "refs/heads/main") is False
