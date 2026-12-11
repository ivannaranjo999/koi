import subprocess

from koi import coauthor, ops, settings
from koi.board import Board


def _repo(tmp_path, name=None, email=None):
    r = tmp_path / "r"
    r.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    if name:
        subprocess.run(["git", "config", "user.name", name], cwd=r, check=True)
    if email:
        subprocess.run(["git", "config", "user.email", email], cwd=r, check=True)
    return r


def test_local_identity(tmp_path):
    assert coauthor.local_identity(_repo(tmp_path, "Ada L", "ada@x.org")) == "Ada L <ada@x.org>"


def test_local_identity_missing(tmp_path):
    assert coauthor.local_identity(_repo(tmp_path, "Ada")) is None


def test_parse():
    assert coauthor.parse("Ada <a@b.c>") == ("Ada", "a@b.c")
    for bad in ("Ada", "Ada <ab>", "Ada <a@b>\nx", "<a@b.c>", "A <a@b.c> <d@e.f>", None, 3):
        assert coauthor.parse(bad) is None


def test_trailer():
    assert coauthor.trailer("Ada <a@b.c>") == "Co-authored-by: Ada <a@b.c>"
    assert coauthor.trailer("garbage") is None
    assert coauthor.trailer(None) is None
    assert coauthor.trailer("Ada <a@b.c>", "off") is None
    assert coauthor.trailer("Ada <a@b.c>", "Bo <1+bo@users.noreply.github.com>") == \
        "Co-authored-by: Bo <1+bo@users.noreply.github.com>"
    assert coauthor.trailer(None, "Bo <b@c.d>") == "Co-authored-by: Bo <b@c.d>"
    assert coauthor.trailer("koi <koi@localhost>") is None


def test_trailers_for_dedupes():
    got = coauthor.trailers_for(["Ada <a@b.c>", "Bo <b@b.c>", "Ada2 <A@B.C>", "bad", None])
    assert got == ["Co-authored-by: Ada <a@b.c>", "Co-authored-by: Bo <b@b.c>"]


def test_ticket_requested_by(tmp_path):
    b = Board(tmp_path / "board")
    t = b.create("old")
    assert t.requested_by is None
    t = b.get(ops.create_goal(b, "x", requested_by="Ada <a@b.c>").split()[0])
    assert t.requested_by == "Ada <a@b.c>"
    t = b.get(ops.create_goal(b, "y").split()[0])
    assert "requested_by" not in t.meta


def test_setting_validation():
    s = settings.find("git.co_author")
    assert s is not None
    assert settings.validate(s, "off") == "off"
    assert settings.validate(s, "Ada <a@b.c>")
    assert settings.validate(s, None) is None
    for bad in ("nope", "Ada <ab>"):
        try:
            settings.validate(s, bad)
        except ValueError:
            continue
        raise AssertionError(bad)



def test_children_inherit_requested_by(cfg, tmp_path):
    from koi.engine import Engine
    from koi.store import Store
    from conftest import FakeRunner
    e = Engine(cfg, runner=FakeRunner(lambda *a, **k: None), store=Store(cfg.db_path))
    parent = e.board.create("P", requested_by="Ada <a@b.c>")
    f = tmp_path / "1-part.md"
    f.write_text("---\ntitle: Part\nrole: programmer\n---\n\n## Goal\nx\n")
    ids = e._import_tickets(parent, [f])
    assert e.board.get(ids[0]).requested_by == "Ada <a@b.c>"


# --- commit identity ---------------------------------------------------------------------------------------
ADA = "Ada <ada@example.com>"
BOB = "Bob <bob@example.com>"
KOI_TRAILER = "Co-authored-by: koi <koi@localhost>"


def test_commit_identity_setting(cfg):
    from koi import config
    assert config.GitConfig().commit_identity == "human-author"
    s = {x.key: x for x in settings.all_settings()}["git.commit_identity"]
    assert s.type == "enum" and "koi-author" in s.choices
    try:
        settings.validate(s, "bogus")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid value accepted")


def test_project_human_and_resolve(tmp_path):
    r = _repo(tmp_path, "Repo Dev", "dev@example.com")
    assert coauthor.project_human(r, BOB) == BOB
    assert coauthor.project_human(r, "off") == "Repo Dev <dev@example.com>"
    assert coauthor.project_human(r, None) == "Repo Dev <dev@example.com>"
    assert coauthor.resolve_human(ADA, r, BOB) == ADA
    assert coauthor.resolve_human(None, r, BOB) == BOB  # old ticket
    assert coauthor.resolve_human("koi <koi@localhost>", r, None) == "Repo Dev <dev@example.com>"


def _sub(base, n):
    (base / n).mkdir()
    return base / n


def test_koi_never_the_project_human(tmp_path):
    koi_repo = _repo(_sub(tmp_path, "k"), "koi", "koi@localhost")
    assert coauthor.project_human(koi_repo, None) is None
    assert coauthor.project_human(koi_repo, "koi <koi@localhost>") is None
    assert coauthor.resolve_human(None, koi_repo, "koi <koi@localhost>") is None
    dev = _repo(_sub(tmp_path, "d"), "Dev", "dev@example.com")
    assert coauthor.project_human(dev, "koi <KOI@localhost>") == "Dev <dev@example.com>"
    assert coauthor.commit_identity("human-author", [None], koi_repo, "koi <koi@localhost>") == (None, [])


def test_no_human(tmp_path):
    r = _repo(tmp_path)
    assert coauthor.project_human(r, None) is None
    assert coauthor.commit_identity("human-author", [None], r) == (None, [])
    assert coauthor.commit_identity("human-author", [ADA], r, "off") == (ADA, [KOI_TRAILER])


def test_commit_identity_modes(tmp_path):
    r = _repo(tmp_path, "Repo Dev", "dev@example.com")
    assert coauthor.commit_identity("human-author", [ADA, BOB, "ada <ADA@example.com>"], r) == \
        (ADA, [KOI_TRAILER, f"Co-authored-by: {BOB}"])
    assert coauthor.commit_identity("human-author", ["koi <koi@localhost>"], r) == \
        ("Repo Dev <dev@example.com>", [KOI_TRAILER])
    assert coauthor.commit_identity("koi-author", [ADA, BOB, ADA], r) == \
        (None, [f"Co-authored-by: {ADA}", f"Co-authored-by: {BOB}"])
    assert coauthor.commit_identity("off", [ADA], r) == (None, [])
    # no human resolvable behaves like koi-author
    r2 = tmp_path / "r2"
    r2.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=r2, check=True)
    assert coauthor.commit_identity("human-author", [None], r2) == (None, [])


def test_workspace_author(tmp_path, monkeypatch):
    from koi import gitops
    for who in ("AUTHOR", "COMMITTER"):  # conftest pins these; real runs do not set them
        monkeypatch.delenv(f"GIT_{who}_NAME")
        monkeypatch.delenv(f"GIT_{who}_EMAIL")
    host = _repo(tmp_path, "Host", "host@example.com")
    g = lambda *a, cwd=host: gitops.git(*a, cwd=cwd)
    g("checkout", "-q", "-b", "main")
    (host / "a.txt").write_text("a")
    g("add", "."); g("commit", "-qm", "init")
    g("checkout", "-q", "-b", "feat")
    (host / "b.txt").write_text("b")
    g("add", "."); g("commit", "-qm", "feat")
    g("checkout", "-q", "main")
    (host / "c.txt").write_text("c")
    g("add", "."); g("commit", "-qm", "main moves")
    trailers = [KOI_TRAILER]
    ws = tmp_path / "ws"
    gitops.prepare_workspace(host, ws, "refs/heads/main", "work", trailers, ADA)
    (ws / "w.txt").write_text("w")
    g("add", ".", cwd=ws); g("commit", "-qm", "work", cwd=ws)
    fmt = "%an <%ae>|%cn <%ce>|%B"
    out = g("log", "-1", f"--format={fmt}", cwd=ws)
    assert out.startswith(f"{ADA}|koi <koi@localhost>|") and KOI_TRAILER in out
    ws2 = tmp_path / "ws2"
    ok, _ = gitops.merge_in_workspace(host, ws2, "refs/heads/main", "feat", "Merge feat", trailers, ADA)
    assert ok
    out = g("log", "-1", f"--format={fmt}", cwd=ws2)
    assert out.startswith(f"{ADA}|koi <koi@localhost>|") and KOI_TRAILER in out
    assert len(g("log", "-1", "--format=%P", cwd=ws2).split()) == 2
    # merge_many: author as optional 4th element
    ws3 = tmp_path / "ws3"
    ok, _, n = gitops.merge_many_in_workspace(host, ws3, "refs/heads/main", [("feat", "Merge feat", trailers, BOB)])
    assert ok and n == 1
    assert g("log", "-1", "--format=%an <%ae>", cwd=ws3) == BOB
    # without author nothing changes
    ws4 = tmp_path / "ws4"
    gitops.merge_in_workspace(host, ws4, "refs/heads/main", "feat", "Merge feat")
    assert g("log", "-1", "--format=%an <%ae>", cwd=ws4) == "koi <koi@localhost>"
