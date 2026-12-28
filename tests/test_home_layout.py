"""The top of ~/.koi: its README.md, the unknown items of `koi doctor` and the pid file of `koi up`."""

import os

import pytest

from koi import cli, doctor, home_layout, paths
from koi.cli import main


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "h"
    monkeypatch.setenv("KOI_HOME", str(h))
    for n in ("config", "projects", "state", "venv", "kai"):
        (h / n).mkdir(parents=True)
    return h


def run(*argv) -> int:
    try:
        return main(list(argv))
    except SystemExit as e:  # there is no project
        return e.code


def test_a_command_writes_the_readme_and_refreshes_it(home):
    run("status")
    assert (home / "README.md").read_text() == home_layout.README
    (home / "README.md").write_text("old text")
    run("status")
    assert (home / "README.md").read_text() == home_layout.README


@pytest.mark.parametrize("cmd", ["smoke", "doctor", "down"])
def test_these_commands_do_not_write_the_readme(home, cmd):
    run(cmd)
    assert not (home / "README.md").exists()


def test_kai_does_not_write_the_readme(home, monkeypatch):
    from koi.kai import inside

    monkeypatch.setattr(inside, "inside", lambda: True)
    monkeypatch.setattr(inside, "refusal", lambda args, argv: None)
    run("status")
    assert not (home / "README.md").exists()


def test_a_home_that_cannot_be_written_does_not_stop_koi(home):
    (home / "README.md").mkdir()  # writing it raises OSError
    home_layout.write_readme()
    assert (home / "README.md").is_dir()


def test_doctor_lists_unknown_items(home):
    (home / "README.md").write_text("r")
    assert doctor.check_layout(None) == []
    (home / "stray").mkdir()
    (home / "stray" / "x").write_text("x")
    (home / "old.txt").write_text("x")
    checks = doctor.check_layout(None)
    assert len(checks) == 1 and not checks[0].required and not checks[0].ok
    assert "stray" in checks[0].detail and "old.txt" in checks[0].detail and "projects/<name>/" in checks[0].fix


def test_files_of_the_flat_layout_are_unknown_items_and_stay(home):
    (home / "config.yaml").write_text("limits: {}\n")
    (home / "alpha" / "brain").mkdir(parents=True)
    (home / "beta").mkdir()
    (home / "beta" / "koi.yaml").write_text("name: beta\n")
    run("status")
    assert [n for n, _ in home_layout.unknown_leftovers()] == ["alpha", "beta", "config.yaml"]
    assert (home / "beta" / "koi.yaml").exists() and not paths.global_config().exists()


def test_the_pid_of_koi_up(home):
    assert cli._pid_alive() is None
    paths.pid_file().write_text(str(os.getppid()))
    assert cli._pid_alive() == os.getppid()
    paths.pid_file().write_text(str(os.getpid()))  # after a self-update koi keeps its pid
    assert cli._pid_alive() is None
    paths.pid_file().write_text("no number")
    assert cli._pid_alive() is None
