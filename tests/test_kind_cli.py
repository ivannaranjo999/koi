"""`koi idea --bug` and `koi goal --bug` (T-129)."""
import pytest

from koi import cli, config as config_mod, projects


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


@pytest.mark.parametrize("cmd", ["idea", "goal"])
def test_bug_flag_creates_bug_and_default_is_feature(proj, cmd):
    from koi.board import Board

    assert cli.main(["-p", "demo", "--no-input", cmd, "--bug", "Crash", "on", "save"]) == 0
    assert cli.main(["-p", "demo", "--no-input", cmd, "Nicer", "export"]) == 0
    kinds = {t.title: t.kind for t in Board(proj.board_dir).tickets()}
    assert kinds == {"Crash on save": "bug", "Nicer export": "feature"}
