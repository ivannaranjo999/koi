"""Remote data without the engine (T-497): what is due, folders, the swap, the command's environment."""
import datetime as dt

import pytest

from koi import deploy_process, paths, remote_data
from koi.remote_data_config import RemoteData
from koi.store import Store

SOURCE = RemoteData("stats", "true", every_hours=2)


def ago(hours):
    return (remote_data.now() - dt.timedelta(hours=hours)).isoformat()


def put(folder, name, text):
    (folder / name).mkdir(parents=True)
    (folder / name / "a.txt").write_text(text)


def test_due():
    assert remote_data.due(SOURCE, {})
    assert not remote_data.due(SOURCE, {"started": ago(1), "state": "failed"})
    assert remote_data.due(SOURCE, {"started": ago(1)}, requested=True)
    assert remote_data.due(SOURCE, {"started": ago(2.1)})


def test_request_is_pending_until_its_id_is_in_the_state(tmp_path):
    store = Store(tmp_path / "koi.db")
    assert remote_data.pending_request(store, "stats", {}) is None
    req = remote_data.request(store, "stats", "you")
    assert remote_data.pending_request(store, "stats", {"request": "older"}) == req
    assert remote_data.pending_request(store, "stats", {"request": req["id"]}) is None


def test_folders_are_private_and_new(cfg):
    folder = remote_data.source_dir("demo", "stats")
    new, run = remote_data.make_folders(folder)
    (new / "half").mkdir()
    (new / "half" / "x").write_text("x")
    (new / "half").chmod(0o500)  # `scp -p` keeps read-only folders
    (run / "fetch.exit").write_text("0")
    assert remote_data.make_folders(folder) == (new, run)
    assert not list(new.iterdir()) and not list(run.iterdir())
    for private in (paths.remote_data_dir("demo"), folder, new, run):
        assert private.stat().st_mode & 0o777 == 0o700


def test_links_and_folders_are_no_files(tmp_path):
    new = tmp_path / "new"
    (new / "sub").mkdir(parents=True)
    (new / "link").symlink_to("/etc/hostname")
    assert not remote_data.has_files(new) and not remote_data.has_files(tmp_path / "missing")
    (new / "sub" / "empty.csv").touch()
    assert remote_data.has_files(new)


@pytest.mark.parametrize("before", [
    ("new",), ("new", "current"), ("new", "current", "old"),  # not begun
    ("new", "old"),  # killed between the two renames
    ("current", "old"), ("current",),  # killed before the old copy was deleted
])
def test_swap_finishes_from_every_point(tmp_path, before):
    for name in before:
        put(tmp_path, name, "good" if name == "new" or "new" not in before and name == "current" else "older")
    remote_data.swap(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["current"]
    assert (tmp_path / "current" / "a.txt").read_text() == "good"


def test_repair_brings_the_last_good_copy_back(tmp_path):
    put(tmp_path, "old", "good")
    remote_data.repair(tmp_path)
    assert (tmp_path / "current" / "a.txt").read_text() == "good" and not (tmp_path / "old").exists()
    remote_data.repair(tmp_path)
    assert (tmp_path / "current").is_dir()


def test_environment_has_nothing_from_koi_env_files(cfg, monkeypatch):
    paths.ensure_secret_file(paths.secrets_env(), "LINEAR_TOKEN=mcp-secret\n")
    paths.ensure_secret_file(paths.project_env("other"), "OTHER_TOKEN=other-secret\n")
    for name in ("LINEAR_TOKEN", "OTHER_TOKEN", "GITHUB_TOKEN", "KOI_SHA"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent")
    env = deploy_process.host_env(remote_data.env_file_names())
    assert env["SSH_AUTH_SOCK"] == "/tmp/agent" and "PATH" in env
    assert not {"LINEAR_TOKEN", "OTHER_TOKEN", "GITHUB_TOKEN", "KOI_SHA"} & set(env)
