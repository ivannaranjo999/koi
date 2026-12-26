"""Daily backup of settings, boards and brains: the job `backup` (T-153)."""
from __future__ import annotations

import datetime as dt
import stat
import tarfile

import pytest

from koi import config as config_mod, home_backup, jobs, mounts, paths, upkeep_lock
from koi.kai import mounts as kai_mounts
from tests.kai_helpers import SECRET, write
from tests.test_engine import make_engine

NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc)
KEPT = {"config/koi.yaml", "config/projects/a.yaml", "config/skills/s/SKILL.md", "projects/a/board/T-1.md",
        "projects/a/brain/Map.md", "projects/a/house-rules.md"}
SECRETS = {"config/secrets.env", "config/projects/a.env"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "koi"
    monkeypatch.setenv("KOI_HOME", str(home))
    for rel in KEPT:
        write(home / rel, "tick_seconds: 5\n" if rel == "config/koi.yaml" else "text\n")
    for rel in ("config/secrets.env", "config/projects/a.env", "config/secrets.env~", "config/notes.txt",
                "config/skills/s/.env", "projects/a/board/x.env", "projects/a/other/big", "state/koi.db"):
        write(home / rel)
    return home


def settings(home, text):
    (home / "config/koi.yaml").write_text(text)


def content(archive):
    with tarfile.open(archive) as tar:
        return {m.name: tar.extractfile(m).read().decode() if m.isfile() else None for m in tar}


def names():
    return [p.name for _, p in home_backup.archives()]


def test_backup_has_settings_boards_and_brains_but_no_secrets(home):
    text = home_backup.job(now=NOW)
    assert text.startswith("koi-20261226T120000Z.tar.gz: 6 files, ") and text.endswith(", without secrets")
    ((_, archive),) = home_backup.archives()
    found = content(archive)
    assert set(found) == KEPT and SECRET not in "".join(found.values())
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600 and stat.S_IMODE(archive.parent.stat().st_mode) == 0o700
    assert [p.name for p in archive.parent.iterdir()] == [archive.name]


def test_secrets_only_when_asked_and_agents_never_get_them(home):
    settings(home, "backup_secrets: true\n")
    assert home_backup.job(now=NOW).endswith(", with secrets")
    ((_, archive),) = home_backup.archives()
    assert archive.name.endswith("-secrets.tar.gz") and set(content(archive)) == KEPT | SECRETS
    assert "koi backup with secrets" in mounts.is_secret(archive.parent)
    assert archive in kai_mounts.secret_files()
    covers = [m for m in kai_mounts.plan().mounts if str(paths.backups_dir()) in m.path]
    assert [(m.host, m.path) for m in covers] == [(str(paths.kai_empty_dir()), str(paths.backups_dir()))]


def test_one_a_day_for_all_projects_and_by_hand_at_once(home):
    home_backup.job(now=NOW)
    hour = dt.timedelta(hours=1)
    assert "is from today" in home_backup.job(now=NOW + hour)
    home_backup.job(by_hand=True, now=NOW + 2 * hour)
    home_backup.job(now=NOW + 24 * hour)
    assert len(names()) == 3


def test_the_newest_stay_and_other_files_are_left_alone(home):
    settings(home, "backup_keep: 2\n")
    mine = write(paths.backups_dir() / "my-copy.tar.gz")
    texts = [home_backup.job(now=NOW + dt.timedelta(days=d)) for d in range(3)]
    assert names() == ["koi-20261228T120000Z.tar.gz", "koi-20261227T120000Z.tar.gz"]
    assert texts[2].endswith("; 1 old deleted") and mine.exists()


def test_keep_zero_makes_none_and_deletes_none(home):
    home_backup.job(now=NOW)
    settings(home, "backup_keep: 0\n")
    assert home_backup.job(by_hand=True, now=NOW + dt.timedelta(days=9)) == "off: backup_keep is 0"
    assert len(names()) == 1


def test_a_failed_backup_leaves_nothing_and_keeps_the_old_ones(home, monkeypatch):
    settings(home, "backup_keep: 1\n")
    home_backup.job(now=NOW)
    monkeypatch.setattr(home_backup.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        home_backup.job(now=NOW + dt.timedelta(days=1))
    assert [p.name for p in paths.backups_dir().iterdir()] == ["koi-20261226T120000Z.tar.gz"]


def test_links_planted_on_a_board_are_not_followed_but_linked_settings_are_saved(home, tmp_path):
    outside = write(tmp_path / "outside")
    (home / "projects/a/board/link.md").symlink_to(outside)
    (home / "projects/a/board/dir").symlink_to(tmp_path)
    (home / "config/koi.yaml").unlink()
    (home / "config/koi.yaml").symlink_to(write(tmp_path / "dotfiles.yaml", "tick_seconds: 7\n"))
    home_backup.job(now=NOW)
    found = content(home_backup.archives()[0][1])
    assert found["config/koi.yaml"] == "tick_seconds: 7\n"
    assert found["projects/a/board/link.md"] is found["projects/a/board/dir"] is None
    assert SECRET not in "".join(v or "" for v in found.values())


def test_two_projects_never_write_at_once(home):
    with upkeep_lock.hold(home_backup.JOB) as mine:
        assert mine and "another project" in home_backup.job(now=NOW)
    assert not names()


def test_job_runs_through_koi_job_run(home, cfg):
    cfg.jobs.disabled = []
    engine = make_engine(cfg, lambda role, spec: None)
    assert jobs.run_now(engine, "backup").startswith("backup: ok: koi-")
    (check,) = home_backup.doctor_check()
    assert check.ok and check.detail.startswith("1 in ")


@pytest.mark.parametrize("line", ["backup_keep: -1", "backup_keep: many", "backup_secrets: 'no'", "home_max_gb: -1",
                                  "home_max_gb: true", "home_max_gb: .inf", "home_max_gb: .nan"])
def test_settings_that_delete_or_copy_are_checked(home, line):
    settings(home, line + "\n")
    with pytest.raises(ValueError, match=line.split(":")[0]):
        config_mod.load_global()
