"""`git.version_scheme`: with `linux` the ticket kinds pick the version, never the changelog words."""

import pytest

from koi import lifecycle, next_release, release as rel
from koi.board import Board
from koi.config_sections import GitConfig
from koi.views.ticket import release_info

from engine_helpers import happy_agent, make_engine
from test_release import _dev_setup, git


def _done(board: Board, kind: str, title: str = "T", parent: str | None = None, status: str = "done"):
    t = board.create(title, status=status)
    meta = {"kind": kind, **({"parent": parent} if parent else {})}
    return board.update(t.id, **meta)


@pytest.mark.parametrize("kinds,want", [
    (["feature"], "1.1.0"), (["bug", "feature", "chore"], "1.1.0"), (["bug"], "1.0.1"),
    (["chore", "chore"], "1.0.1"), ([], "1.0.1"),
])
def test_linux_rule(kinds, want):
    text = "## Unreleased\n\n- BREAKING: gone\n- Add a thing\n"
    assert rel.next_version(text, "v1.0.0", kinds=kinds) == want


def test_second_number_has_no_limit():
    assert rel.next_version("", "v1.99.0", kinds=["feature"]) == "1.100.0"
    assert rel.latest_tag(["v1.99.0", "v1.100.0", "v1.9.0"]) == "v1.100.0"
    assert lifecycle.latest_tag(["a refs/tags/v1.100.0", "b refs/tags/v1.99.0"]) == "v1.100.0"
    with pytest.raises(rel.ReleaseError):
        rel.next_version("", "v1.100.0", "1.99.0", kinds=[])


@pytest.mark.parametrize("kinds", [None, ["bug"]])
def test_override_with_both_rules(kinds):
    assert rel.next_version("- x", "v1.0.0", "2.0.0", kinds=kinds) == "2.0.0"
    with pytest.raises(rel.ReleaseError, match="not greater"):
        rel.next_version("- x", "v1.0.0", "1.0.0", kinds=kinds)


def test_hotfix_raises_the_third_number():
    assert rel.next_patch("v1.1.0") == "v1.1.1"


def test_unknown_scheme_is_refused():
    assert GitConfig().version_scheme == "semantic"
    with pytest.raises(ValueError, match="version_scheme"):
        GitConfig(version_scheme="other")


def test_ticket_kinds(cfg):
    board = Board(cfg.board_dir)
    idea = _done(board, "feature", "idea", status="split")
    bug_idea = _done(board, "bug", "bug idea", status="split")
    part = _done(board, "chore", "part", parent=idea.id)
    other = _done(board, "chore", "other", parent=bug_idea.id)
    open_feature = _done(board, "feature", "open", status="ready")
    ids = [part.id, other.id, open_feature.id, "T-999"]
    assert next_release.ticket_kinds(cfg, board, ids) is None  # semantic
    cfg.git.version_scheme = "linux"
    assert next_release.ticket_kinds(cfg, board, ids) == ["feature", "chore"]


@pytest.mark.parametrize("scheme,kind,line,want", [
    ("linux", "feature", "- BREAKING: the old command is gone", "1.1.0"),
    ("linux", "feature", "- Dashboard shows the pond", "1.1.0"),
    ("linux", "bug", "- BREAKING: a crash is fixed", "1.0.1"),
    ("linux", "bug", "- Add the missing check", "1.0.1"),
    ("semantic", "bug", "- BREAKING: a crash is fixed", "2.0.0"),
    ("semantic", "feature", "- Dashboard shows the pond", "1.0.1"),
])
def test_release_and_get_release_agree(cfg, tmp_path, scheme, kind, line, want):
    cfg.git.co_author = "off"
    _dev_setup(cfg, tmp_path, f"{line}\n")
    git("tag", "v1.0.0", "main", cwd=cfg.repo)
    git("push", "-q", "origin", "v1.0.0", cwd=cfg.repo)
    cfg.git.version_scheme = scheme
    e = make_engine(cfg, happy_agent)
    t = _done(e.board, kind)
    e._note_unreleased(t.id)
    assert release_info(cfg, e.store, e.board)["next_version"] == f"v{want}"
    assert e.release() == want
    assert release_info(cfg, e.store, e.board)["next_version"] is None  # nothing waits any more
