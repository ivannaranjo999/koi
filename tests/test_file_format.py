"""A ticket that rewrites a whole file's line endings, byte order mark or encoding goes back in a project with small
changes only (T-636)."""

import time
from pathlib import Path

import pytest

from koi import file_format, project_kind

from conftest import git
from test_engine_damage import choices, notes, roles, run

LINES = [f"line {i}" for i in range(40)]
CRLF = "".join(f"{x}\r\n" for x in LINES).encode()
LF = CRLF.replace(b"\r\n", b"\n")
LATIN = "".join(f"caf\xe9 {x}\r\n" for x in LINES).encode("latin-1")
UTF8 = LATIN.decode("latin-1").encode()
BOM = b"\xef\xbb\xbf"
EIGHT = file_format.EIGHT_BIT


@pytest.mark.parametrize("old, new, what", [
    (CRLF, LF, "line endings CRLF → LF"),
    (LF, CRLF, "line endings LF → CRLF"),
    (LF.replace(b"\n", b"\r"), LF, "line endings CR → LF"),
    (b"one\r\n", b"two\n", "line endings CRLF → LF"),
    (CRLF, LF + b"new\r\n", "line endings CRLF → LF (40 lines)"),
    (CRLF + b"".join(b"lf %d\n" % i for i in range(12)), CRLF + b"".join(b"lf %d\r\n" % i for i in range(12)),
     "line endings LF → CRLF (12 lines)"),  # a mixed file made uniform
    (LATIN, UTF8, f"encoding {EIGHT} → UTF-8"),
    (LATIN, UTF8.replace(b"\r\n", b"\n"), f"encoding {EIGHT} → UTF-8, line endings CRLF → LF"),
    (LATIN, LATIN.decode("utf-8", "replace").encode(), f"encoding {EIGHT} → UTF-8; special characters were lost"),
    (LATIN, LATIN.replace(b"\xe9", b"?"), "special characters replaced by `?`"),
    (UTF8, LATIN, f"encoding UTF-8 → {EIGHT}"),
    (BOM + UTF8, UTF8, "byte order mark removed"),
    (UTF8, BOM + UTF8, "byte order mark added"),
    (UTF8.decode().encode("utf-16"), UTF8, "encoding UTF-16 LE → UTF-8"),
])
def test_a_changed_format(old, new, what):
    assert file_format.compare(old, new) == what


@pytest.mark.parametrize("old, new", [
    (CRLF, CRLF.replace(b"line 7\r\n", b"line seven\r\nand more\r\n")),
    (CRLF, CRLF.replace(b"line 7\r\n", b"line seven\n")),  # one line, not the file
    (CRLF + b"\n", CRLF + b"\r\n"),  # a stray ending repaired
    (CRLF, CRLF + b"\n" * 50),
    (LATIN, LATIN.replace(b" 7\r\n", b" 7 \xe8\r\n")),
    (LATIN, LATIN + b"caf\xc3\xa9\r\n"),
    (LF, LF + b"caf\xe9\n"),  # the first special character of a file
    (UTF8 + b"stray \xe9\r\n", UTF8 + "stray é\r\n".encode()),
    (UTF8, b"\r\n".join(b"cafe" for _ in LINES)),  # characters taken out of a UTF-8 file: work, not format
    (b"\0\r\n" + CRLF, b"\0\n" + LF),  # binary
    (b"", BOM + LF), (LF, b""), (b"x", b"y"),
])
def test_a_normal_edit(old, new):
    assert file_format.compare(old, new) == ""


def test_a_long_file_is_quick():
    old = "".join(f"caf\xe9 {i}\r\n" for i in range(100_000)).encode("latin-1")
    start = time.process_time()
    assert file_format.compare(old, old.decode("latin-1").encode()) == f"encoding {EIGHT} → UTF-8"
    assert time.process_time() - start < 10  # well under a second; line by line it took minutes


def commit(repo, files):
    for name, data in files.items():
        (repo / name).unlink() if data is None else (repo / name).write_bytes(data)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "work", cwd=repo)


def test_which_files_count(repo):
    old = {n: CRLF for n in ("a.js", "b.js", "yarn.lock", "gen.js", "git.js", "gone.js")}
    commit(repo, {".gitattributes": b"gen.js linguist-generated\ngit.js text\n", **old})
    git("checkout", "-q", "-b", "t", cwd=repo)
    commit(repo, {**{n: LF for n in old}, "gone.js": None, "b.js": None, "moved.js": CRLF, "new.js": b"other\n" * 9})
    found = file_format.changes(repo, "main", "refs/heads/t")
    assert [c.path for c in found] == ["a.js"]  # not: new, moved as it was, deleted, generated, or git's own ending
    assert file_format.short(found) == "a.js: line endings CRLF → LF"
    commit(repo, {"moved.js": CRLF.replace(b"line 1\r\n", b"line one\r\n")})
    assert len(file_format.changes(repo, "main", "refs/heads/t")) == 1


def rewritten(cfg, small, extra, plan):
    cfg.code.small_changes = small
    assert project_kind.small(cfg) is small
    (cfg.repo / "page.js").write_bytes(CRLF)
    good = CRLF.replace(b"line 7\r\n", b"line seven\r\n").decode()

    return run(cfg, [({"page.js": good.replace("\r\n", "\n")}, extra), ({"page.js": good}, {})],
               touches=plan)


@pytest.fixture(autouse=True)
def exact_writes(monkeypatch):
    """The scripted agent writes text; keep its line endings as they are."""
    real = Path.write_text
    monkeypatch.setattr(Path, "write_text", lambda self, text, *a, **k: real(self, text, *a, **{"newline": "", **k}))


def test_a_rewritten_file_goes_back_whatever_the_reason(cfg):
    e, t = rewritten(cfg, True, {"removal_reason": "the file needed new line endings"}, ["feature.py", "page.js"])
    assert t.status == "ready_to_merge" and roles(e)[:3] == ["builder", "builder", "reviewer"]
    text = notes(e, t.id)
    assert "- page.js: line endings CRLF → LF" in text and "merge-base origin/main HEAD" in text
    assert [(d["kind"], d["choice"]) for d in e.store.decisions(t.id) if d["kind"] == "file_format"] == [
        ("file_format", "sent back")]
    assert e.store.run(e.store.damage_rows()[0]["run_id"])["quality"] == 0


def test_one_attempt_for_both_problems(cfg):
    e, t = rewritten(cfg, True, {}, ["feature.py"])  # page.js is outside the plan too
    assert t.status == "ready_to_merge" and roles(e)[:3] == ["builder", "builder", "reviewer"]
    assert choices(e, t.id) == ["sent back"]
    assert "Unrelated code" in notes(e, t.id) and "The format of whole files" in notes(e, t.id)


def test_other_projects_are_not_checked(cfg):
    e, t = rewritten(cfg, False, {}, ["feature.py", "page.js"])
    assert t.status == "ready_to_merge" and roles(e)[:2] == ["builder", "reviewer"]


def test_an_error_never_holds_a_ticket(cfg, monkeypatch):
    def boom(*a):
        raise RuntimeError("boom")
    monkeypatch.setattr(file_format, "changes", boom)
    e, t = rewritten(cfg, True, {}, ["feature.py", "page.js"])
    assert t.status == "ready_to_merge" and roles(e)[:2] == ["builder", "reviewer"]
    assert e.store.events_of_kind("damage_error")
