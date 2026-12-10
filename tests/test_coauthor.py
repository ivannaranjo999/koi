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
