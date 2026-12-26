"""The guard inside koi-kai ends when a secret becomes readable (T-451)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from kai_helpers import SECRET, write
from koi.kai import guard

SRC = Path(guard.__file__).resolve().parents[2]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """KOI_HOME as the container sees it: every secret file reads as empty."""
    monkeypatch.setenv("KOI_HOME", str(tmp_path))
    for rel in ("config/secrets.env", "config/projects/a.env", "state/backup-1.tar.gz", "state/config-backups/1-a.env"):
        write(tmp_path / rel, "")
    return tmp_path


def test_all_hidden_is_fine(home):
    assert guard.watch(once=True) == 0


def test_no_koi_folders_is_fine(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "none"))
    assert guard.watch(once=True) == 0


@pytest.mark.parametrize("rel", ["config/secrets.env", "config/projects/a.env", "state/backup-1.tar.gz",
                                 "state/config-backups/1-a.env", "config/projects/new.env", "config/secrets.env~",
                                 "state/backups/koi-20260101T000000Z-secrets.tar.gz"])
def test_a_visible_secret_ends_it_without_printing_it(home, rel, capsys):
    write(home / rel)
    assert guard.watch(once=True) == 1
    err = capsys.readouterr().err
    assert rel in err and SECRET not in err


def test_a_file_that_appears_later_ends_it(home):
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            write(home / "config/projects/new.env")

    assert guard.watch(sleep=sleep) == 1
    assert waits == [2.0, 2.0, 2.0]


@pytest.mark.parametrize("text", ["", "\n", "# TOKEN goes here\n\nGITHUB_TOKEN=\nexport A=\nB=\"\"\n"])
def test_empty_and_template_files_stay(home, text):
    write(home / "config/projects/new.env", text)
    assert guard.watch(once=True) == 0


@pytest.mark.parametrize("text", ["#x\nA=1\n", "loose-token\n", "A=\nB= x\n"])
def test_filled_files_do_not(home, text):
    write(home / "config/projects/new.env", text)
    assert guard.watch(once=True) == 1


def test_a_template_archive_is_still_an_archive(home):
    write(home / "state/backup-2.tar.gz", "# only a comment\n")
    assert guard.watch(once=True) == 1


def test_what_cannot_be_checked_counts_as_exposed(home, monkeypatch):
    os.mkfifo(home / "config/projects/pipe.env")
    assert guard.is_exposed(home / "config/projects/pipe.env")
    path = write(home / "config/projects/new.env")
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError()))
    assert guard.is_exposed(path)


def test_as_the_container_runs_it(home):
    cmd = [sys.executable, "-P", "-m", "koi.kai.guard", "--once"]
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    assert subprocess.run(cmd, cwd=home, env=env).returncode == 0
    write(home / "config/projects/new.env")
    assert subprocess.run(cmd, cwd=home, env=env, capture_output=True).returncode == 1
