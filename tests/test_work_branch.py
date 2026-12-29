"""Work branch (dev) vs release branch (main)."""

import pytest

from conftest import git
from koi import config as config_mod, gitworkspace
from test_autonomy import _with_remote
from test_engine import happy_agent, make_engine, run_until_quiet


def test_release_branch_alone_means_one_branch(tmp_path):
    (tmp_path / "koi.yaml").write_text("project: {name: x, repo: /tmp/x}\ngit: {release_branch: trunk}\n")
    g = config_mod.load(tmp_path / "koi.yaml").git
    assert g.work_branch == g.release_branch == "trunk"
    (tmp_path / "koi.yaml").write_text("project: {name: x, repo: /tmp/x}\ngit: {work_branch: dev}\n")
    g = config_mod.load(tmp_path / "koi.yaml").git
    assert (g.work_branch, g.release_branch) == ("dev", "main")
    for text in ("", "git: {release_branch: null}\n"):
        (tmp_path / "koi.yaml").write_text("project: {name: x, repo: /tmp/x}\n" + text)
        g = config_mod.load(tmp_path / "koi.yaml").git
        assert (g.work_branch, g.release_branch) == ("main", "main")


def test_release_mode_validated(tmp_path):
    (tmp_path / "koi.yaml").write_text("project: {name: x, repo: /tmp/x}\ngit: {release: sometimes}\n")
    with pytest.raises(ValueError):
        config_mod.load(tmp_path / "koi.yaml")


def test_ensure_noop_when_same(repo):
    gitworkspace.ensure_work_branch(repo, None, "main", "main")
    assert git("branch", "--list", cwd=repo).split() == ["*", "main"]


def test_ensure_creates_locally_without_remote(repo):
    gitworkspace.ensure_work_branch(repo, None, "dev", "main")
    assert git("rev-parse", "dev", cwd=repo) == git("rev-parse", "main", cwd=repo)


def test_ensure_creates_and_pushes_with_remote(cfg, tmp_path):
    remote = _with_remote(cfg, tmp_path)
    gitworkspace.ensure_work_branch(cfg.repo, "origin", "dev", "main")
    assert git("rev-parse", "dev", cwd=remote) == git("rev-parse", "main", cwd=remote)


def test_ensure_reuses_existing_and_remote_only(cfg, tmp_path):
    remote = _with_remote(cfg, tmp_path)
    git("checkout", "-q", "-b", "dev", cwd=cfg.repo)
    (cfg.repo / "d.txt").write_text("d")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "dev work", cwd=cfg.repo)
    git("push", "-q", "origin", "dev", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)
    dev = git("rev-parse", "dev", cwd=cfg.repo)
    gitworkspace.ensure_work_branch(cfg.repo, "origin", "dev", "main")
    assert git("rev-parse", "dev", cwd=cfg.repo) == dev  # not reset
    git("branch", "-q", "-D", "dev", cwd=cfg.repo)  # remote only
    gitworkspace.ensure_work_branch(cfg.repo, "origin", "dev", "main")
    assert git("rev-parse", "dev", cwd=cfg.repo) == dev


@pytest.mark.usefixtures("manual_release")
def test_auto_merge_lands_on_dev_and_leaves_main(cfg, tmp_path):
    remote = _with_remote(cfg, tmp_path)
    cfg.git.work_branch = "dev"
    main_before = git("rev-parse", "main", cwd=remote)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Ship it")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert "feature.py" in git("ls-tree", "--name-only", "dev", cwd=remote)
    assert git("rev-parse", "main", cwd=remote) == main_before
    assert git("log", "-1", "--format=%s", "dev", cwd=remote).startswith(f"{t.id}: Ship it")
    assert not e.self_updated


@pytest.mark.usefixtures("manual_release")
def test_local_only_dev(cfg):
    cfg.git.work_branch = "dev"
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Ship it")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert "feature.py" in git("ls-tree", "--name-only", "dev", cwd=cfg.repo)
    assert "feature.py" not in git("ls-tree", "--name-only", "main", cwd=cfg.repo)
