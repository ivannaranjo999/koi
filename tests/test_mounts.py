import sqlite3
import subprocess
from pathlib import Path

import pytest

from koi import config as config_mod, mounts, settings


def _git(cwd, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    (r / "tracked.txt").write_text("x")
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "i")
    return r


def _clone(tmp_path, repo):
    c = tmp_path / "work" / "repo"
    subprocess.run(["git", "clone", "-q", str(repo), str(c)], check=True, capture_output=True)
    return c.parent, c


def test_defaults_none():
    assert config_mod.RunnerConfig().mounts is None
    assert config_mod.RunnerConfig().mount_copy_max_mb == 500
    assert config_mod.RunnerConfig().mounts_rw is False


@pytest.mark.parametrize("sub", [".ssh", ".gnupg", ".claude", ".aws", ".config/gcloud", ".azure", ".kube", ".docker",
                                 ".mozilla", ".config/google-chrome", ".config/chromium", ".ssh/id_rsa", ""])
def test_secret_matrix(sub):
    assert mounts.is_secret(Path.home() / sub)


def test_secret_others(tmp_path):
    from koi import paths
    assert mounts.is_secret(paths.config_dir())
    assert mounts.is_secret(paths.config_dir() / "secrets.env")
    assert mounts.is_secret(paths.home())  # contains config
    assert mounts.is_secret("/")
    assert mounts.is_secret("/var/run/docker.sock")
    assert mounts.is_secret(tmp_path / "x" / "docker.sock")
    assert mounts.is_secret(tmp_path / "app.env")
    assert mounts.is_secret(tmp_path / ".env")
    assert mounts.is_secret(Path.home().parent)
    assert mounts.is_secret("~")
    assert mounts.is_secret(tmp_path / "data") is None


def test_normalize(repo, tmp_path):
    ms = mounts.normalize(["data.db", {"path": "~/x", "mode": "ro"}, str(tmp_path / "a" / "data.db"),
                           {"path": "/tmp/data.db", "mode": "rw"}], repo)
    assert ms[0].host == repo / "data.db" and ms[0].rel == "data.db" and ms[0].mode == "snapshot"
    assert ms[1].host == Path.home() / "x" and ms[1].rel is None and ms[1].mode == "ro"
    assert [m.name for m in ms[::2]] == ["data.db", "data.db-2"] and ms[3].name == "data.db-3"


@pytest.mark.parametrize("bad", ["x", [3], [{"mode": "ro"}], [{"path": "a", "mode": "wx"}], [{"path": "a", "x": 1}], [""]])
def test_normalize_errors(bad, repo):
    with pytest.raises(ValueError):
        mounts.normalize(bad, repo)
    with pytest.raises(ValueError):
        mounts.validate(bad)


def test_plan(tmp_path):
    ok = tmp_path / "ok"
    ok.mkdir()
    ms = [mounts.Mount(Path.home() / ".ssh", name="a"), mounts.Mount(tmp_path / "gone", name="b"),
          mounts.Mount(ok, "rw", "c")]
    kept, dropped = mounts.plan(ms, config_mod.RunnerConfig())
    assert [m.mode for m in kept] == ["ro"] and "mounts_rw" in kept[0].note
    assert len(dropped) == 2 and "refused" in dropped[0][1] and "missing" in dropped[1][1]
    kept, _ = mounts.plan(ms, config_mod.RunnerConfig(mounts_rw=True))
    assert kept[0].mode == "rw"


def test_settings(tmp_path):
    s = settings.find("runner.mounts")
    assert settings.validate(s, [{"path": "/d", "mode": "ro"}]) == [{"path": "/d", "mode": "ro"}]
    with pytest.raises(ValueError):
        settings.validate(s, [{"path": "/d", "mode": "zz"}])
    with pytest.raises(ValueError):
        settings._check_scope(settings.find("runner.mounts_rw"), "global_default")
    assert settings.find("runner.mounts").default is None


def test_sqlite_wal(repo, tmp_path):
    db = tmp_path / "live.db"
    con = sqlite3.connect(db)
    con.execute("pragma journal_mode=wal")
    con.execute("create table t(a)")
    con.execute("insert into t values (1)")
    con.commit()
    con.execute("insert into t values (2)")
    con.commit()  # still in the -wal file
    work, clone = _clone(tmp_path, repo)
    [p] = mounts.prepare(work, clone, mounts.normalize([str(db)], repo), config_mod.RunnerConfig())
    con.close()
    assert p.method == "sqlite-backup" and p.target == work / "data" / "live.db" and p.seconds >= 0
    assert sqlite3.connect(p.target).execute("select count(*) from t").fetchone() == (2,)


def test_in_repo_untracked_and_tracked(repo, tmp_path):
    (repo / "scratch").mkdir()
    (repo / "scratch" / "f.txt").write_text("hello")
    work, clone = _clone(tmp_path, repo)
    ms = mounts.normalize(["scratch", "tracked.txt"], repo)
    a, b = mounts.prepare(work, clone, ms, config_mod.RunnerConfig())
    assert (clone / "scratch" / "f.txt").read_text() == "hello" and a.method.startswith(("cp", "python"))
    assert b.method == "tracked"
    st = subprocess.run(["git", "status", "--porcelain"], cwd=clone, capture_output=True, text=True).stdout
    assert st.strip() == ""


def test_cap_falls_back_to_ro(repo, tmp_path, monkeypatch):
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * 100)
    work, clone = _clone(tmp_path, repo)
    monkeypatch.setattr(mounts, "_cp", lambda *a: False)  # no reflink support
    [p] = mounts.prepare(work, clone, mounts.normalize([str(big)], repo), config_mod.RunnerConfig(mount_copy_max_mb=0))
    assert p.mode == "ro" and p.target == big and "too big to copy" in p.note and p.method == "mount"
    assert p.seconds >= 0 and not (work / "data").exists()


def test_listing(repo, tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("secret contents")
    work, clone = _clone(tmp_path, repo)
    pr = mounts.prepare(work, clone, mounts.normalize([str(f)], repo), config_mod.RunnerConfig())
    out = mounts.write_listing(tmp_path / "ctx", pr, "/work")
    text = out.read_text()
    assert str(f) in text and "/work/data/f.txt" in text and "snapshot" in text and "secret contents" not in text
