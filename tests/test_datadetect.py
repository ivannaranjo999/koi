import os
import sqlite3
import subprocess

import pytest

from koi import datadetect


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def put(repo, rel, text="x"):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def sqlite_file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("create table t(x)")
    con.commit()
    con.close()
    return path


@pytest.fixture
def proj(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    git(repo, "init", "-q")
    put(repo, ".gitignore", "*.db\ndata/\nprivate/\nnode_modules/\n.env\n")
    return repo


def found(repo):
    git(repo, "add", "-A")
    return {c.path: c for c in datadetect.detect(repo)}


def test_ignored_db_data_folder_and_sqlite_url(proj):
    sqlite_file(proj / "app.db")
    put(proj, "data/rows.csv", "1,2,3")
    sqlite_file(proj / "private/shop.bin")
    put(proj, "settings.py", "# db\nURL = 'sqlite:///private/shop.bin'\n")
    got = found(proj)
    assert list(got) == ["private/shop.bin", "app.db", "data"]
    assert got["private/shop.bin"].source == "settings.py:2"
    assert got["private/shop.bin"].kind == got["app.db"].kind == "sqlite"
    assert got["data"].kind == "folder" and got["data"].size == 5


def test_not_sqlite_noise_and_tracked_paths_are_dropped(proj):
    put(proj, "fake.db", "not a database")
    sqlite_file(proj / "node_modules/x/cache.db")
    put(proj, "node_modules/x/data/a")
    put(proj, "media/logo.svg")
    put(proj, "docker-compose.yml", "volumes:\n  - ./media:/m\n  - .:/app\n  - named:/v\n")
    assert found(proj) == {}


def test_compose_volume_file_url_and_absolute_path(proj, tmp_path):
    put(proj, "deploy/pg/dump")
    put(proj, ".gitignore", "deploy/pg/\nprisma/dev.db\n")
    put(proj, "deploy/docker-compose.yml", "volumes:\n  - ./pg:/var/lib/pg\n")
    sqlite_file(proj / "prisma/dev.db")
    put(proj, "prisma/conf.ts", "const u = 'file:./dev.db'\n")
    ext = put(tmp_path, "shared/samples/a.txt").parent
    put(proj, "c.toml", f'samples = "{ext}"\nurl = "https://x.org{ext}"\n')
    got = found(proj)
    assert set(got) == {"deploy/pg", "prisma/dev.db", str(ext)}
    assert got[str(ext)].source == "c.toml:1"


def test_env_files_are_never_read_and_secrets_never_proposed(proj, tmp_path, monkeypatch):
    home = tmp_path / "home2"
    monkeypatch.setenv("HOME", str(home))
    key = put(home, ".ssh/id_rsa")
    other = put(tmp_path, "out/only-in-env.txt")
    put(proj, ".env", f"DB={other}\n")
    put(proj, "conf/.env.yaml", f"db: {other}\n")
    os.symlink("../.env", proj / "conf/link.yaml")
    put(proj, "data/.env", "S=1")
    put(proj, "data/a.csv")
    put(proj, "s.py", f"K='{key}'\nE='{proj / '.env'}'\nS='/usr/share/zoneinfo'\nT='/tmp'\n")
    git(proj, "add", "-f", "-A")
    assert datadetect.detect(proj) == []
