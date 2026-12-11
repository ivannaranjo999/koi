import subprocess

from koi import brainmaint as bm


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def _fixture(tmp_path, git=True):
    repo = tmp_path / "repo"
    (repo / "src/koi/web").mkdir(parents=True)
    for f in ("src/koi/a.py", "src/koi/web/s.py", "src/koi/b.py"):
        (repo / f).write_text("x\n")
    b = tmp_path / "brain"
    b.mkdir()
    (b / "Map.md").write_text("---\nupdated: 2026-01-01\ntags: [m]\n---\n[[Map - Core]]\n")
    (b / "Map - Core.md").write_text(
        "---\nupdated: 2026-01-01\ntags: [m]\n---\n[[Map]]\n| path | purpose |\n| --- | --- |\n"
        "| `src/koi/a.py` | a |\n| `src/koi/gone.py` | gone |\n| `src/koi/*.py` | glob |\n"
        "| `~/.koi/x` | home |\n| `/etc/x` | abs |\n| `https://x.y/z` | url |\n| `src/koi/web/` | dir |\n")
    if git:
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
    return b, repo


def test_check_flags(tmp_path):
    b, repo = _fixture(tmp_path)
    (b / "Big.md").write_text("[[Map]]\n" + "x\n" * 30)
    (b / "Map.md").write_text((b / "Map.md").read_text() + "[[Nope]]\n")
    r = bm.check(b, repo, 15)
    assert r.missing_paths == ["Map - Core: src/koi/gone.py"]
    assert r.broken_links == ["Map: [[Nope]]"]
    assert [o.split(":")[0] for o in r.oversize] == ["Big"]
    assert r.unlisted == ["src/koi/b.py"]


def test_fix_adds_once_and_is_idempotent(tmp_path):
    b, repo = _fixture(tmp_path)
    before = (b / "Map - Core.md").read_text()
    assert bm.fix(b, repo, "2026-12-10") == ["Map - Core: added src/koi/b.py"]
    text = (b / "Map - Core.md").read_text()
    assert "updated: 2026-12-10" in text and text.count("`src/koi/b.py`") == 1
    for line in before.splitlines():
        if not line.startswith("updated:"):
            assert line in text
    assert bm.fix(b, repo, "2027-01-01") == []
    assert (b / "Map - Core.md").read_text() == text
    assert bm.check(b, repo, 60).unlisted == []
    assert any("undescribed" in ln for ln in bm.attention(bm.check(b, repo, 60), b))


def test_attention_file(tmp_path):
    b, repo = _fixture(tmp_path)
    out = tmp_path / "att.md"
    bm.write_attention(out, bm.attention(bm.check(b, repo, 60), b))
    assert "src/koi/gone.py" in out.read_text()
    bm.write_attention(out, [])
    assert not out.exists()


def test_non_git_repo(tmp_path):
    b, repo = _fixture(tmp_path, git=False)
    r = bm.check(b, repo, 60)
    assert r.unlisted == [] and bm.fix(b, repo, "2026-12-10") == []


def test_plain_dir_inside_git_tree_is_not_a_repo(tmp_path):
    _git(tmp_path, "init", "-q")
    b, repo = _fixture(tmp_path, git=False)
    _git(tmp_path, "add", "-A")
    r = bm.check(b, repo, 60)
    assert r.unlisted == [] and bm.fix(b, repo, "2026-12-10") == []
