"""The rule for reusing a full check after branches moved (`koi.check_reuse`)."""
from conftest import git

from koi import check_reuse

LINES = "a\n\n\n\n\n\nz\n"


def _commit(repo, branch, name, text):
    git("checkout", "-q", branch, cwd=repo)
    (repo / name).write_text(text)
    git("add", ".", cwd=repo); git("commit", "-q", "-m", name, cwd=repo)
    sha = git("rev-parse", "HEAD", cwd=repo).strip()
    git("checkout", "-q", "main", cwd=repo)
    return sha


def _setup(repo):
    _commit(repo, "main", "shared.py", LINES)
    base = _commit(repo, "main", "CHANGELOG.md", "# Changelog\n")
    git("branch", "t", cwd=repo)
    _commit(repo, "t", "mine.py", "1\n")
    return base, _commit(repo, "t", "CHANGELOG.md", "# Changelog\n- mine\n")


def _merge_main(repo):
    git("checkout", "-q", "t", cwd=repo)
    git("merge", "-q", "--no-edit", "main", cwd=repo)
    sha = git("rev-parse", "HEAD", cwd=repo).strip()
    git("checkout", "-q", "main", cwd=repo)
    return sha


def test_overlap_ignores_union_files(cfg):
    assert check_reuse.overlap(cfg.repo, {"CHANGELOG.md", "a.py", "b"}, {"CHANGELOG.md", "a.py"}) == {"a.py"}


def test_same_work_and_still_valid(cfg):
    repo = cfg.repo
    base, sha = _setup(repo)
    rec = {"sha": sha, "base": base}
    assert check_reuse.still_valid(repo, rec, sha, base)
    moved = _commit(repo, "main", "other.py", "2\n")
    tip = _merge_main(repo)
    assert check_reuse.same_work(repo, sha, tip, moved)
    assert check_reuse.still_valid(repo, rec, tip, moved)
    extra = _commit(repo, "t", "late.py", "3\n")
    assert not check_reuse.same_work(repo, sha, extra, moved)
    assert not check_reuse.same_work(repo, extra, sha, moved)  # not an ancestor


def test_overlapping_landing_and_unknown_commits_are_not_valid(cfg):
    repo = cfg.repo
    base, _ = _setup(repo)
    sha = _commit(repo, "t", "shared.py", LINES.replace("a", "A"))
    moved = _commit(repo, "main", "shared.py", LINES.replace("z", "Z"))
    assert not check_reuse.still_valid(repo, {"sha": sha, "base": base}, sha, moved)
    assert not check_reuse.still_valid(repo, {"sha": sha, "base": "0" * 40}, sha, moved)
    assert not check_reuse.still_valid(repo, {"sha": sha}, sha, moved)
    assert not check_reuse.same_work(repo, "0" * 40, sha, moved)
