"""What kAI's container can see (T-451)."""

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kai_helpers import add_project, make_home, write
from koi.kai import birth, mounts


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = make_home(tmp_path)
    monkeypatch.setenv("KOI_HOME", str(h))
    return h


def args():
    return [m.arg() for m in mounts.plan().mounts]


def test_exact_mounts_for_two_projects(home, tmp_path):
    empty, code = f"{home}/state/kai-empty", tmp_path / "code"
    assert args() == [
        f"{home}:{home}",
        f"{empty}:{empty}:ro",
        f"{empty}:{home}/config/secrets.env:ro",
        f"{empty}:{home}/config/projects/a.env:ro",
        f"{empty}:{home}/config/projects/b.env:ro",
        f"{empty}:{home}/state/config-backups/20260101T000000Z-a.env:ro",
        f"{empty}:{home}/state/backup-20260101.tar.gz:ro",
        f"{home}/state/kai-empty-dir:{home}/state/backups:ro",
        f"{home}/state/kai-empty-dir:{home}/removed:ro",
        f"{code}/a:{code}/a:ro",
        f"{empty}:{code}/a/.env:ro",
        f"{empty}:{code}/a/.env.local:ro",
        f"{code}/b:{code}/b:ro",
    ]


def test_editor_copies_of_env_files_are_hidden_but_project_settings_are_not(home, tmp_path):
    for name in ("secrets.env~", ".secrets.env.swp", "secrets.env.bak"):
        write(home / "config" / name)
    (tmp_path / "code/c").mkdir()
    add_project(home, "my.env", tmp_path / "code/c")
    hidden = {p.name for p in mounts.plan().hidden}
    assert {"secrets.env~", ".secrets.env.swp", "secrets.env.bak", "my.env.env"} <= hidden
    assert "my.env.yaml" not in hidden


def test_refused_missing_and_broken_projects_are_reported(home, tmp_path):
    user = Path.home()
    (user / ".ssh").mkdir()
    for name, repo in (("home", user), ("above", user.parent), ("ssh", user / ".ssh"), ("koihome", home),
                       ("config", home / "config"), ("gone", tmp_path / "gone")):
        add_project(home, name, repo)
    write(home / "config/projects/broken.yaml", "project: [")
    colon = tmp_path / "x:y"
    colon.mkdir()
    add_project(home, "colon", colon)
    plan = mounts.plan()
    assert {n for n, _ in plan.skipped} == {"home", "above", "ssh", "koihome", "config", "gone", "broken", "colon"}
    repos = {m.path for m in plan.mounts if m.host == m.path} - {str(home), f"{home}/state/kai-empty"}
    assert repos == {f"{tmp_path}/code/a", f"{tmp_path}/code/b"}


def test_a_link_to_a_refused_place_is_refused(home, tmp_path):
    (Path.home() / ".ssh").mkdir()
    (tmp_path / "link").symlink_to(Path.home() / ".ssh")
    add_project(home, "link", tmp_path / "link")
    assert [n for n, _ in mounts.plan().skipped] == ["link"]


def test_two_projects_on_one_repo_mount_it_once(home, tmp_path):
    add_project(home, "again", tmp_path / "code/a")
    found = args()
    assert len(found) == len({a.split(":")[1] for a in found})


def test_env_folder_and_dangling_link_are_left_alone_but_a_pipe_is_hidden(home, tmp_path):
    b = tmp_path / "code/b"
    (b / ".env").mkdir()  # a python venv
    (b / ".env.gone").symlink_to(b / "nowhere")
    os.mkfifo(b / ".env.pipe")
    assert [p.name for p in mounts.plan().hidden if p.parent == b] == [".env.pipe"]


def test_a_secret_docker_cannot_hide_stops_the_start(home):
    write(home / "config/projects/a:b.env")
    with pytest.raises(RuntimeError, match="cannot mount"):
        mounts.plan()


def test_identity_changes_when_a_hidden_file_is_replaced(home):
    before = mounts.plan().identity()
    secrets = home / "config/secrets.env"
    if birth.born_ns(secrets) is None:
        pytest.skip("this disk has no creation times")
    secrets.write_text("CLAUDE_CODE_OAUTH_TOKEN=other\n")  # in place: the cover stays
    assert mounts.plan().identity() == before
    os.replace(write(home / "config/new"), secrets)
    assert mounts.plan().identity() != before


@pytest.mark.parametrize("creation_times", [True, False])
def test_identity_changes_when_a_new_file_gets_the_old_inode_number(home, tmp_path, monkeypatch, creation_times):
    if not creation_times:
        monkeypatch.setattr(birth, "born_ns", lambda path: None)
    plan, env = mounts.plan(), tmp_path / "code/a/.env"
    assert env in plan.hidden
    # as on ext4, where the next new file takes the number of the deleted one
    monkeypatch.setattr(Path, "stat", lambda self, **kw: SimpleNamespace(
        st_dev=1, st_ino=1, st_ctime_ns=os.stat(self).st_ctime_ns))
    before = plan.identity()
    assert plan.identity() == before
    time.sleep(0.05)  # file times move in steps of a few milliseconds
    env.unlink()
    env.write_text("TOKEN=new\n")
    changed = [new[0] for old, new in zip(before, plan.identity()) if old != new]
    assert changed == [str(env)]


def test_creation_time_of_a_file(tmp_path):
    f = write(tmp_path / "f")
    born = birth.born_ns(f)
    if born is None:
        pytest.skip("this disk has no creation times")
    assert abs(born / 1e9 - time.time()) < 60
    time.sleep(0.05)
    f.write_text("changed in place")
    f.chmod(0o600)
    assert birth.born_ns(f) == born
    assert birth.born_ns(tmp_path / "missing") is None
