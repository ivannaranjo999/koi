"""Releases of a project that has no CHANGELOG.md: the notes come from ticket titles or commit subjects."""

import pytest

from conftest import git
from test_autonomy import _with_remote
from test_engine import happy_agent, run_until_quiet
from test_release import _commit, make_engine


def _bare_setup(cfg, tmp_path, split: bool):
    """No CHANGELOG.md and no version file."""
    _commit(cfg.repo, {"README.md": "x\n"}, "base")
    remote = _with_remote(cfg, tmp_path)
    cfg.git.work_branch = "dev" if split else "main"
    if split:
        git("checkout", "-q", "-b", "dev", cwd=cfg.repo)
        git("push", "-q", "origin", "dev", cwd=cfg.repo)
    return remote


def _work(cfg, name: str, subject: str):
    _commit(cfg.repo, {name: "1\n"}, subject)
    git("push", "-q", "origin", cfg.git.work_branch, cwd=cfg.repo)


@pytest.mark.parametrize("split", [False, True])
def test_release_without_changelog(cfg, tmp_path, split):
    remote = _bare_setup(cfg, tmp_path, split)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fix the thing", status="done")
    _work(cfg, "g.py", f"{t.id}: work (merged by koi)")
    tip = git("rev-parse", "HEAD", cwd=cfg.repo)
    assert e._release_inputs()[1] == [f"- Fix the thing ({t.id})"]
    assert e.release_text() == "released v0.1.0"
    assert f"- Fix the thing ({t.id})" in git("tag", "-l", "--format=%(contents)", "v0.1.0", cwd=remote)
    if split:
        assert git("log", "-1", "--format=%P", "main", cwd=remote).split()[1] == tip
        assert f"- Fix the thing ({t.id})" in git("log", "-1", "--format=%b", "main", cwd=remote)
        assert git("rev-parse", "dev", cwd=remote) == git("rev-parse", "main", cwd=remote)
    else:
        assert git("rev-parse", "v0.1.0^{commit}", cwd=remote) == tip
    assert "CHANGELOG.md" not in git("ls-tree", "--name-only", "v0.1.0", cwd=remote)
    assert e.release_text().startswith("release failed: nothing to release")
    if not split:  # split: the local release branch ref may lag behind the pushed release
        assert e._release_inputs()[1] == []
    # commits without a ticket: their subjects; "Add ..." is a minor release
    git("pull", "-q", "--ff-only", "origin", cfg.git.work_branch, cwd=cfg.repo)
    if split:
        git("fetch", "-q", "origin", "main:main", cwd=cfg.repo)
    _work(cfg, "h.py", "Add h")
    assert e._release_inputs()[1] == ["- Add h"]
    assert e.release_text() == "released v0.2.0"
    assert "- Add h" in git("tag", "-l", "--format=%(contents)", "v0.2.0", cwd=remote)
    assert "CHANGELOG.md" not in git("ls-tree", "--name-only", "v0.2.0", cwd=remote)


@pytest.mark.parametrize("split", [False, True])
def test_auto_release_without_changelog(cfg, tmp_path, split):
    remote = _bare_setup(cfg, tmp_path, split)
    cfg.git.release = "auto"
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fix the thing", status="done", kind="bug")
    _work(cfg, "g.py", f"{t.id}: work (merged by koi)")
    e._note_unreleased(t.id)
    e.auto_release()
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    assert "CHANGELOG.md" not in git("ls-tree", "--name-only", "main", cwd=remote)


def test_hotfix_without_changelog_creates_none(cfg, tmp_path):
    remote = _bare_setup(cfg, tmp_path, split=True)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fix crash", hotfix=True)
    run_until_quiet(e, 40)
    t = e.board.get(t.id)
    assert t.status == "done" and t.meta["released"] == "v0.1.0"
    assert f"- Fix crash ({t.id})" in git("tag", "-l", "--format=%(contents)", "v0.1.0", cwd=remote)
    for ref in ("v0.1.0", "dev"):
        assert "CHANGELOG.md" not in git("ls-tree", "--name-only", ref, cwd=remote)
