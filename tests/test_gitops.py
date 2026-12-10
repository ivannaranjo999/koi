import pytest

from conftest import git
from koi import gitops


@pytest.mark.parametrize("url", [
    "https://github.com/ivannaranjo999/koi.git",
    "https://github.com/ivannaranjo999/koi",
    "git@github.com:ivannaranjo999/koi.git",
    "git@github-koi:ivannaranjo999/koi.git",
])
def test_github_slug(repo, url):
    git("remote", "add", "origin", url, cwd=repo)
    assert gitops.github_slug(repo, "origin") == "ivannaranjo999/koi"


def test_non_github_remote(repo):
    git("remote", "add", "origin", "git@gitlab.com:someone/thing.git", cwd=repo)
    assert gitops.github_slug(repo, "origin") is None


# --- Co-authored-by trailers (T-141) ---
import subprocess as _sp

_CA = "Co-authored-by: Ada <ada@example.com>"


def _msg(ws, rev="HEAD"):
    return _sp.run(["git", "log", "-1", "--format=%B", rev], cwd=ws, capture_output=True, text=True).stdout.rstrip("\n")


def _ident(ws):
    return _sp.run(["git", "log", "-1", "--format=%an <%ae>|%cn <%ce>"], cwd=ws, capture_output=True,
                   text=True).stdout.strip()


def _ws(repo, tmp_path, trailers, branch="koi/x"):
    ws = tmp_path / "ws"
    gitops.prepare_workspace(repo, ws, "HEAD", branch, trailers)
    return ws


def test_commit_and_leftovers_get_trailer(repo, tmp_path):
    ws = _ws(repo, tmp_path, [_CA])
    (ws / "a.txt").write_text("a")
    git("add", "-A", cwd=ws)
    git("commit", "-q", "-m", "T-1: agent work", cwd=ws)
    assert _msg(ws).endswith("T-1: agent work\n\n" + _CA)
    (ws / "b.txt").write_text("b")
    assert gitops.commit_leftovers(ws, "T-1: wip")
    assert _msg(ws) == "T-1: wip\n\n" + _CA
    assert "ada" not in _ident(ws).lower()  # credit is a trailer only; author/committer untouched


def test_no_duplicate_and_none_without_lines(repo, tmp_path):
    ws = _ws(repo, tmp_path, [_CA])
    (ws / "a.txt").write_text("a")
    git("add", "-A", cwd=ws)
    git("commit", "-q", "-m", f"T-1: x\n\n{_CA}", cwd=ws)
    assert _msg(ws).count("Co-authored-by") == 1
    gitops.set_trailers(ws, [])
    assert not (ws / ".git/hooks/prepare-commit-msg").exists()
    (ws / "b.txt").write_text("b")
    gitops.commit_leftovers(ws, "T-1: plain")
    assert "Co-authored-by" not in _msg(ws)


def test_merge_and_conclude_get_trailer(repo, tmp_path):
    ws = _ws(repo, tmp_path, None, branch=None)
    base = gitops.git("rev-parse", "HEAD", cwd=ws)
    other = tmp_path / "o"
    gitops.prepare_workspace(repo, other, "HEAD", "koi/y")
    (other / "y.txt").write_text("y")
    git("add", "-A", cwd=other)
    git("commit", "-q", "-m", "y", cwd=other)
    gitops.harvest(repo, other, "koi/y")
    git("fetch", "-q", str(repo), "+refs/heads/koi/y:refs/heads/koi/y", cwd=ws)
    gitops.set_trailers(ws, [_CA])
    ok, _ = gitops.merge_into_workspace(ws, "koi/y", "T-2: merged")
    assert ok and _msg(ws) == "T-2: merged\n\n" + _CA
    # conflict then conclude
    git("reset", "-q", "--hard", base, cwd=ws)
    (ws / "c.txt").write_text("one")
    git("add", "-A", cwd=ws)
    git("commit", "-q", "-m", "c1", cwd=ws)
    (other / "c.txt").write_text("two")
    git("add", "-A", cwd=other)
    git("commit", "-q", "-m", "c2", cwd=other)
    gitops.harvest(repo, other, "koi/y")
    git("fetch", "-q", str(repo), "+refs/heads/koi/y:refs/heads/koi/y", cwd=ws)
    ok, files = gitops.merge_keep_conflict(ws, "koi/y", "T-2: conflicted")
    assert not ok
    (ws / "c.txt").write_text("both")
    git("add", "c.txt", cwd=ws)
    gitops.conclude_merge(ws)
    assert _msg(ws).endswith("\n\n" + _CA) and _msg(ws).count("Co-authored-by") == 1


def test_failing_interpret_trailers_never_blocks(repo, tmp_path, monkeypatch):
    ws = _ws(repo, tmp_path, [_CA])
    hook = ws / ".git/hooks/prepare-commit-msg"
    hook.write_text(hook.read_text().replace("git interpret-trailers", "git interpret-trailers --bogus-flag"))
    (ws / "a.txt").write_text("a")
    assert gitops.commit_leftovers(ws, "T-1: still commits")
    assert _msg(ws) == "T-1: still commits"


def test_set_trailers_rejects_newlines_and_quotes(repo, tmp_path):
    ws = _ws(repo, tmp_path, None)
    with pytest.raises(ValueError):
        gitops.set_trailers(ws, ["Co-authored-by: A <a@b.c>\nX: y"])
    gitops.set_trailers(ws, ["Co-authored-by: O'Neil $(touch /tmp/koi-pwn) <o@x.io>"])
    (ws / "a.txt").write_text("a")
    gitops.commit_leftovers(ws, "m")
    assert _msg(ws).endswith("Co-authored-by: O'Neil $(touch /tmp/koi-pwn) <o@x.io>")


def test_merge_many_per_branch_trailers(repo, tmp_path):
    for n, who in (("a", "Ada <ada@example.com>"), ("b", "Bo <bo@example.com>")):
        w = tmp_path / n
        gitops.prepare_workspace(repo, w, "HEAD", f"koi/{n}")
        (w / f"{n}.txt").write_text(n)
        git("add", "-A", cwd=w)
        git("commit", "-q", "-m", n, cwd=w)
        gitops.harvest(repo, w, f"koi/{n}")
    ws = tmp_path / "m"
    ok, _, n = gitops.merge_many_in_workspace(repo, ws, "HEAD", [
        ("koi/a", "merge a", ["Co-authored-by: Ada <ada@example.com>"]), ("koi/b", "merge b")])
    assert ok and n == 2
    assert _msg(ws, "HEAD^") == "merge a\n\nCo-authored-by: Ada <ada@example.com>"
    assert _msg(ws) == "merge b"
