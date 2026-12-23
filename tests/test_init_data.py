import sys
from argparse import Namespace

import pytest
import yaml

from koi import cli, paths
from koi.commands import data_init


@pytest.fixture
def data_repo(repo):
    (repo / "data").mkdir()
    (repo / "data/a.csv").write_text("1")
    (repo / "uploads").mkdir()
    (repo / "uploads/b.png").write_text("2")
    return repo


def mounts_of(name):
    runner = yaml.safe_load(paths.project_config(name).read_text()).get("runner") or {}
    return runner.get("mounts", "unset")


def init(repo, *flags):
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local", *flags]) == 0


def test_yes_saves_the_proposal(data_repo, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    init(data_repo, "--yes")
    assert mounts_of("p") == ["data", "uploads"]
    assert "[x] 1) data" in capsys.readouterr().out


def test_non_tty_without_yes_saves_nothing(data_repo, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    init(data_repo)
    assert mounts_of("p") == "unset"
    assert "Not saved" in capsys.readouterr().out


@pytest.mark.parametrize("answers, saved", [
    ([""], ["data", "uploads"]),
    (["2"], ["uploads"]),
    (["9", "1 2"], ["data", "uploads"]),
    (["none"], []),
])
def test_answers(data_repo, monkeypatch, answers, saved):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    init(data_repo)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    left = iter(answers)
    data_init.propose("p", data_repo, Namespace(yes=False), input_fn=lambda _q: next(left))
    assert mounts_of("p") == saved


def test_ctrl_d_saves_nothing(data_repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    init(data_repo)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def eof(_q):
        raise EOFError

    data_init.propose("p", data_repo, Namespace(yes=False), input_fn=eof)
    assert mounts_of("p") == "unset"
