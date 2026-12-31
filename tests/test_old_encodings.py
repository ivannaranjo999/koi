"""Old code goes through koi unharmed: Latin-1 bytes and CRLF line endings in diffs, commands, merges, conflicts and
releases (T-636)."""

import subprocess

import pytest

from koi import conflicts, gitcore, gitmerge, gitworkspace, release, textfile
from koi.engine_parts.common import read_result
from koi.runners import docker as docker_mod
from koi.runners.docker import DockerRunner
from koi.runners.local import LocalRunner

from conftest import git, settle, write_result
from engine_helpers import _planned, happy_agent, make_engine, run_until_quiet

E = b"\xe9"  # é in Latin-1, not valid UTF-8
OLD = b"".join(b"// caf" + E + b" %d\r\n" % i for i in range(40))


def commit(repo, files, message="work"):
    for name, data in files.items():
        (repo / name).write_bytes(data)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", message, cwd=repo)


def blob(repo, rev, path):
    return subprocess.run(["git", "show", f"{rev}:{path}"], cwd=repo, capture_output=True, check=True).stdout


def branches(repo, base, ours, theirs):
    """main = base + ours, branch t = base + theirs."""
    commit(repo, base, "base")
    git("checkout", "-q", "-b", "t", cwd=repo)
    commit(repo, theirs, "theirs")
    git("checkout", "-q", "main", cwd=repo)
    commit(repo, ours, "ours")


# ------------------------------------------------------------------ text that is only read
def test_git_output_that_is_not_utf8(repo):
    commit(repo, {"old.js": OLD})
    assert "caf\ufffd 0\n" in gitcore.git("show", "HEAD:old.js", cwd=repo)


def test_the_diff_of_a_run_keeps_carriage_returns(repo, tmp_path):
    commit(repo, {"old.js": OLD})
    git("checkout", "-q", "-b", "t", cwd=repo)
    commit(repo, {"old.js": OLD.replace(b" 7\r\n", b" 7\n")})
    text = gitworkspace.diff(repo, "main")
    assert "-// caf\ufffd 7\r\n+// caf\ufffd 7\n" in text  # else a review sees two equal lines


def test_local_command_output_that_is_not_utf8(tmp_path):
    assert LocalRunner().run_command(tmp_path, r"printf 'caf\351\n'; exit 1", 10) == (1, "caf\ufffd\n")


def test_docker_command_output_that_is_not_utf8(cfg, tmp_path, monkeypatch):
    real = subprocess.run

    def run(cmd, **kw):  # the process is real, only `docker` is not
        out = r"printf 'caf\351\n'; printf 'err\351\n' >&2; exit 1" if cmd[:2] == ["docker", "run"] else "true"
        return real(["sh", "-c", out], **kw)

    monkeypatch.setattr(docker_mod.subprocess, "run", run)
    assert DockerRunner(cfg.runner).run_command(tmp_path, "make test", 10) == (1, "caf\ufffd\nerr\ufffd\n")


def test_agent_files_that_are_not_utf8(tmp_path):
    (tmp_path / "result.json").write_bytes(b'{"status": "success", "summary": "caf' + E + b'"}')
    assert read_result(tmp_path) == {"status": "success", "summary": "caf\ufffd"}


def test_a_split_ticket_that_is_not_utf8(cfg, tmp_path):
    e = make_engine(cfg, happy_agent)
    f = tmp_path / "01-menu.md"
    f.write_bytes(b"---\ntitle: Fix caf" + E + b"\nkind: bug\n---\n## Goal\ncaf" + E + b"\n")
    [tid] = e._import_tickets(_planned(e), [f])
    assert e.board.get(tid).title == "Fix caf\ufffd"


# ------------------------------------------------------------------ merges
def test_union_merge_keeps_every_byte(repo, tmp_path):
    head = b"# Changes caf" + E + b"\r\n\r\n## Unreleased\r\n\r\n"
    branches(repo, {"CHANGELOG.md": head}, {"CHANGELOG.md": head + b"- ours " + E + b"\r\n"},
             {"CHANGELOG.md": head + b"- theirs " + E + b"\r\n"})
    ok, sha = gitmerge.merge_in_workspace(repo, tmp_path / "ws", "refs/heads/main", "t", "merge")
    assert ok and blob(tmp_path / "ws", sha, "CHANGELOG.md") == (
        head + b"- ours " + E + b"\r\n- theirs " + E + b"\r\n")


def merge_doc(repo, tmp_path, base, ours, theirs, name="guide.md"):
    branches(repo, {name: base}, {name: ours}, {name: theirs})
    ws = tmp_path / "ws"
    gitworkspace.prepare_workspace(repo, ws, "refs/heads/main", None)
    git("fetch", "-q", str(repo), "+refs/heads/t:refs/heads/t", cwd=ws)
    ok, files = gitmerge.merge_keep_conflict(ws, "t", "merge")
    assert not ok
    res = conflicts.apply_rules(ws, files, [], lambda *a: (1, ""))
    return res, (ws / name).read_bytes()


@pytest.mark.parametrize("char", [E, b"\xc3\xa9"], ids=["latin-1", "utf-8"])
def test_docs_rule_keeps_every_byte(repo, tmp_path, char):
    top = b"# Caf" + char + b"\r\n\r\nintro\r\n"
    res, data = merge_doc(repo, tmp_path, top, top + b"ours adds " + char + b" one line", top + b"theirs has another " + char + b"\r\n")
    assert res.remaining == []  # ours has no newline at its end: the one koi adds is the file's own
    assert data == top + b"ours adds " + char + b" one line\r\n" + b"theirs has another " + char + b"\r\n"


def test_docs_rule_splits_lines_at_newlines_only(repo, tmp_path):
    dots = b"\x85"  # … in Windows-1252; Python's str.splitlines ends a line there
    top = b"# Wait" + dots + b"\r\n"
    res, data = merge_doc(repo, tmp_path, top, top + b"ours adds" + dots + b" one line", top + b"theirs has another\r\n")
    assert res.remaining == []
    assert data == top + b"ours adds" + dots + b" one line\r\ntheirs has another\r\n"


def test_docs_rule_leaves_two_encodings_to_the_resolver(repo, tmp_path):
    top = b"# Guide\r\n"
    res, _ = merge_doc(repo, tmp_path, top, top + b"ours adds caf" + E + b"\r\n", top + b"theirs has caf\xc3\xa9 too\r\n")
    assert res.remaining == ["guide.md"]


@pytest.mark.parametrize("attributes", [b"", b"* text=auto eol=crlf\n"], ids=["crlf in git", "crlf only in the checkout"])
def test_resolver_check_on_crlf_files(repo, tmp_path, attributes):
    commit(repo, {".gitattributes": attributes})
    line = lambda text: OLD.replace(b" 5\r\n", b" 5 " + text + b"\r\n")  # noqa: E731
    branches(repo, {"old.js": OLD}, {"old.js": line(b"ours")}, {"old.js": line(b"theirs")})

    def solved(folder, data):
        ws = tmp_path / folder
        gitworkspace.prepare_workspace(repo, ws, "refs/heads/main", None)
        git("fetch", "-q", str(repo), "+refs/heads/t:refs/heads/t", cwd=ws)
        ok, files = gitmerge.merge_keep_conflict(ws, "t", "merge")
        assert not ok
        pre = conflicts.snapshot(ws, files)
        commit(ws, {"old.js": data}, "solved")
        return conflicts.extra_changes(ws, pre)

    assert solved("good", line(b"both")) == []
    assert solved("other", line(b"both").replace(b" 30\r\n", b" 30!\r\n")) == ["old.js"]
    if not attributes:  # with them git itself writes LF
        assert solved("lf", line(b"both").replace(b"\r\n", b"\n")) == ["old.js"]


# ------------------------------------------------------------------ releases
def test_version_bump_keeps_line_endings(tmp_path):
    (tmp_path / "pyproject.toml").write_bytes(b'[project]\r\nname = "x"\r\nversion = "1.0.0"\r\n')
    (tmp_path / "package.json").write_bytes(b'{\r\n  "version": "1.0.0"\r\n}\r\n')
    assert release.bump_files(tmp_path, "1.1.0") == ["pyproject.toml", "package.json"]
    assert (tmp_path / "pyproject.toml").read_bytes() == b'[project]\r\nname = "x"\r\nversion = "1.1.0"\r\n'
    assert (tmp_path / "package.json").read_bytes() == b'{\r\n  "version": "1.1.0"\r\n}\r\n'


def test_release_keeps_an_old_changelog(cfg):
    old = b"## v0.1.0 (2001-01-01)\r\n\r\n- caf" + E + b"\r\n- a stray LF line\n- last\r\n"
    commit(cfg.repo, {"CHANGELOG.md": b"# Changes\r\n\r\n## Unreleased\r\n\r\n" + old})
    git("tag", "v0.1.0", cwd=cfg.repo)
    commit(cfg.repo, {"CHANGELOG.md": b"# Changes\r\n\r\n## Unreleased\r\n\r\n- fix " + E + b"\r\n\r\n" + old})
    cfg.commands.verify = ""
    e = make_engine(cfg, happy_agent)
    e.release()
    settle(e)
    data = blob(cfg.repo, "main", "CHANGELOG.md")
    assert data.startswith(b"# Changes\r\n\r\n## Unreleased\r\n\r\n## v0.1.1 (")
    assert data.endswith(b")\r\n\r\n- fix " + E + b"\r\n\r\n" + old)


def test_changelog_repair_splits_lines_at_newlines_only():
    entry = "- wait\x85 more\x0cfeed"  # … in Windows-1252 read as Latin-1, and a form feed
    text = f"# Changes\n\n## Unreleased\n\n- new\n\n## v0.1.0 (2001-01-01)\n\n{entry}\n"
    assert release.repair_changelog(text, text.replace("- new\n\n", "")) == (text, [])
    late, moved = release.repair_changelog(text, text.replace(f"{entry}\n", ""))
    assert moved == [entry] and f"\n{entry}\n" in late


@pytest.mark.parametrize("old, change, new", [
    (b"a\r\nb\nc", ("b", "B"), b"a\r\nB\r\nc"),  # a changed line gets the file's main ending, the rest stays
    (b"a\r\nb\nc\r\n", ("a\n", "a\nnew\n"), b"a\r\nnew\r\nb\nc\r\n"),
    (E + b"\n", ("\n", " \u2192\n"), E + b" ?\n"),  # no arrow in an 8-bit encoding
    ("é\n".encode(), ("\n", " \u2192\n"), "é \u2192\n".encode()),
    (b"", ("", "x\n"), b"x\n"),
])
def test_write_like(tmp_path, old, change, new):
    f = tmp_path / "f"
    f.write_bytes(old)
    textfile.write_like(f, textfile.read(f).replace(*change, 1))
    assert f.read_bytes() == new


# ------------------------------------------------------------------ the whole way
def test_an_old_file_is_built_reviewed_and_merged(cfg):
    log = b"# Changes caf" + E + b"\r\n\r\n## Unreleased\r\n\r\n"
    commit(cfg.repo, {"old.js": OLD, "CHANGELOG.md": log})
    cfg.code.small_changes = True
    cfg.commands.verify = "make test"
    seen = []

    def agent(role, spec):
        repo = spec.workdir / "repo"
        if role == "builder":
            data = (repo / "old.js").read_bytes().replace(b" 7\r\n", b" 7 changed " + E + b"\r\n")
            commit(repo, {"old.js": data, "CHANGELOG.md": log + b"- ticket " + E + b"\r\n"}, f"{spec.ticket_id}: old")
            (spec.workdir / "out" / "proof").mkdir(parents=True, exist_ok=True)
            (spec.workdir / "out" / "proof" / "run.txt").write_text("$ node old.js\nok\n")
            write_result(spec, {"status": "success", "summary": "built"})
            (spec.workdir / "out" / "handoff.md").write_bytes(b"# handoff\nchanged caf" + E + b"\n")
        else:
            seen.append((spec.workdir / "ctx" / "diff.patch").read_bytes().decode())
            write_result(spec, {"status": "success", "verdict": "approve", "summary": "reviewed"})

    e = make_engine(cfg, agent)
    t = _planned(e)
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert len(seen) == 1 and "+// caf\ufffd 7 changed \ufffd\r\n" in seen[0]
    commit(cfg.repo, {"CHANGELOG.md": log + b"- other " + E + b"\r\n"}, "meanwhile")
    e.merge(e.board.get(t.id))
    settle(e)
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert blob(cfg.repo, "main", "old.js") == OLD.replace(b" 7\r\n", b" 7 changed " + E + b"\r\n")
    text = blob(cfg.repo, "main", "CHANGELOG.md")  # merged as a union, then released
    assert text.startswith(log) and text.endswith(b"\r\n- other " + E + b"\r\n- ticket " + E + b"\r\n")
    assert text.count(b"\n") == text.count(b"\r\n")
