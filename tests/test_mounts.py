import sqlite3
import subprocess
from pathlib import Path

import pytest
import yaml

from koi import config as config_mod, mount_copy, mounts, settings, yamledit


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
    assert mounts.is_secret(paths.kai_home() / ".claude")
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
    monkeypatch.setattr(mount_copy, "_cp", lambda *a: False)  # no reflink support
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


@pytest.mark.parametrize("inner", [".env", "sub/prod.env", "sub/docker.sock"])
def test_folder_with_a_secret_is_refused(tmp_path, inner):
    f = tmp_path / "app" / inner
    f.parent.mkdir(parents=True)
    f.write_text("k")
    why = mounts.is_secret(tmp_path / "app")
    assert why and inner in why
    kept, dropped = mounts.plan([mounts.Mount(tmp_path / "app", name="app")], config_mod.RunnerConfig())
    assert not kept and inner in dropped[0][1]


def test_mixed_folder_brings_only_untracked_files(repo, tmp_path):
    data = repo / "data"
    (data / "sub").mkdir(parents=True)
    (data / ".gitkeep").write_text("")
    (data / "sub" / "kept.txt").write_text("committed")
    (repo / ".gitignore").write_text("*.db\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "data")
    work, clone = _clone(tmp_path, repo)
    con = sqlite3.connect(data / "app.db")
    con.execute("create table t(a)")
    con.commit()
    (data / "sub" / "kept.txt").write_text("local edit")
    (data / "sub" / "new [1].txt").write_text("new")
    [p] = mounts.prepare(work, clone, mounts.normalize(["data"], repo), config_mod.RunnerConfig())
    con.close()
    assert p.method != "tracked" and "sqlite-backup" in p.method
    assert sqlite3.connect(clone / "data" / "app.db").execute("select count(*) from t").fetchone() == (0,)
    assert (clone / "data" / "sub" / "new [1].txt").read_text() == "new"
    assert (clone / "data" / "sub" / "kept.txt").read_text() == "committed"
    st = subprocess.run(["git", "status", "--porcelain"], cwd=clone, capture_output=True, text=True).stdout
    assert st.strip() == ""
    (clone / "data" / "agent.py").write_text("x")  # the agent's own new files still show up
    st = subprocess.run(["git", "status", "--porcelain"], cwd=clone, capture_output=True, text=True).stdout
    assert "data/agent.py" in st


def test_clone_symlink_does_not_redirect_the_copy(repo, tmp_path):
    (repo / "d").mkdir()
    (repo / "d" / "f.txt").write_text("real")
    work, clone = _clone(tmp_path, repo)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.txt").write_text("untouched")
    (clone / "d").symlink_to(outside)
    [p] = mounts.prepare(work, clone, mounts.normalize(["d/f.txt"], repo), config_mod.RunnerConfig())
    assert p.mode == "ro" and (outside / "f.txt").read_text() == "untouched"


def _db(path, rows):
    con = sqlite3.connect(path)
    con.execute("create table t(a)")
    con.executemany("insert into t values (?)", [(i,) for i in range(rows)])
    con.commit()
    con.close()


@pytest.mark.parametrize("in_repo", [False, True])
def test_mount_that_is_a_link_is_copied_not_linked(repo, tmp_path, in_repo):
    base = repo if in_repo else tmp_path
    v2 = base / "v2"
    v2.mkdir()
    _db(v2 / "app.db", 2)
    (v2 / "note.txt").write_text("original")
    (base / "current").symlink_to(v2)
    (base / "note").symlink_to(v2 / "note.txt")
    before = (v2 / "app.db").read_bytes()
    work, clone = _clone(tmp_path, repo)
    ms = mounts.normalize([str(base / "current"), str(base / "note")], repo)
    folder, file = mounts.prepare(work, clone, ms, config_mod.RunnerConfig())
    assert folder.mode == file.mode == "snapshot"
    assert not folder.target.is_symlink() and not file.target.is_symlink()
    assert sqlite3.connect(folder.target / "app.db").execute("select count(*) from t").fetchone() == (2,)
    (folder.target / "note.txt").write_text("changed")
    file.target.write_text("changed")
    assert (v2 / "app.db").read_bytes() == before and (v2 / "note.txt").read_text() == "original"


def test_link_to_a_mixed_repo_folder_keeps_tracked_files(repo, tmp_path):
    (repo / "data").mkdir()
    (repo / "data" / "kept.txt").write_text("committed")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "data")
    work, clone = _clone(tmp_path, repo)
    (repo / "data" / "kept.txt").write_text("local edit")
    (repo / "data" / "new.txt").write_text("new")
    (repo / "current").symlink_to("data")
    mounts.prepare(work, clone, mounts.normalize(["current"], repo), config_mod.RunnerConfig())
    assert (clone / "data" / "kept.txt").read_text() == "committed"
    assert (clone / "data" / "new.txt").read_text() == "new"


@pytest.mark.parametrize("cp_works", [True, False])
@pytest.mark.parametrize("where", ["outside", "repo", "mixed"])
def test_links_inside_a_folder_never_lead_to_the_host(repo, tmp_path, monkeypatch, where, cp_works):
    if not cp_works:
        monkeypatch.setattr(mount_copy, "_cp", lambda *a: False)
    secret = tmp_path / "cookies.sqlite"
    _db(secret, 1)
    folder = (tmp_path if where == "outside" else repo) / "data"
    (folder / "sub").mkdir(parents=True)
    if where == "mixed":  # each link is then a piece of its own
        (folder / "tracked.txt").write_text("x")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "data")
    (folder / "real.txt").write_text("original")
    (folder / "cookies").symlink_to(secret)
    (folder / "up").symlink_to(tmp_path)
    (folder / "back").symlink_to(folder / "real.txt")
    (folder / "sub" / "rel").symlink_to("../real.txt")
    (folder / "loop").symlink_to("loop")
    (folder / "sub").chmod(0o500)
    work, clone = _clone(tmp_path, repo)
    [p] = mounts.prepare(work, clone, mounts.normalize([str(folder)], repo), config_mod.RunnerConfig())
    (folder / "sub").chmod(0o700)
    assert not (p.target / "cookies").is_symlink() and not (p.target / "cookies").exists()
    assert not (p.target / "up").is_symlink() and "2 link(s)" in p.note
    for link in ("back", "sub/rel"):
        assert (p.target / link).resolve() == (p.target / "real.txt").resolve()
    (p.target / "back").write_text("changed")
    assert (folder / "real.txt").read_text() == "original"


def test_links_are_handled_in_a_copy_over_the_cap(repo, tmp_path, monkeypatch):
    real_cp = mount_copy._cp  # stands in for a filesystem with copy-on-write
    monkeypatch.setattr(mount_copy, "_cp", lambda src, dst, _reflink: real_cp(src, dst, "auto"))
    v2 = tmp_path / "v2"
    v2.mkdir()
    (v2 / "f.txt").write_text("original")
    (v2 / "back").symlink_to(v2 / "f.txt")
    (v2 / "out").symlink_to(tmp_path)
    (tmp_path / "current").symlink_to(v2)
    work, clone = _clone(tmp_path, repo)
    ms = mounts.normalize([str(tmp_path / "current")], repo)
    [p] = mounts.prepare(work, clone, ms, config_mod.RunnerConfig(mount_copy_max_mb=0))
    assert p.mode == "snapshot" and not p.target.is_symlink() and "copy-on-write" in p.note and "1 link(s)" in p.note
    (p.target / "back").write_text("changed")
    assert (v2 / "f.txt").read_text() == "original" and not (p.target / "out").is_symlink()


def test_yaml_list_with_mappings():
    value = ["/data/a.db", {"path": "/data/b, c", "mode": "ro"}]
    text = yamledit.set_value("runner:\n  kind: docker\n", "runner.mounts", value)
    assert yaml.safe_load(text)["runner"]["mounts"] == value
    assert yaml.safe_load(yamledit.set_value(text, "runner.mounts", []))["runner"]["mounts"] == []


def test_config_set_and_machine_wide_rw(repo):
    from koi import paths
    cfg_dir = paths.config_dir()
    (cfg_dir / "projects").mkdir(parents=True, exist_ok=True)
    (cfg_dir / "koi.yaml").write_text("defaults:\n  runner:\n    mounts_rw: true\n")
    project = paths.project_config("demo")
    project.write_text(f"project:\n  repo: {repo}\n")
    value = [{"path": "/data/b", "mode": "ro"}]
    settings.set_value("project", "demo", "runner.mounts", value)
    cfg = config_mod.load("demo", with_secrets=False)
    assert cfg.runner.mounts == value and cfg.runner.mounts_rw is False
    settings.set_value("project", "demo", "runner.mounts_rw", True)
    assert config_mod.load("demo", with_secrets=False).runner.mounts_rw is True
