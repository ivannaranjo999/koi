"""The web API never needs the project's repo (T-122): the Docker dashboard mounts only ~/.koi."""

from koi.web.assets import page_source
import json
import shutil
from types import SimpleNamespace

from koi import ops
from koi.board import Board
from koi.web.server import load_project

from test_supervisor_web import call, home, web, make_repo  # noqa: F401  (fixtures)


def _tickets(web, tmp_path):
    """A repo-less project with an idea, an in-flight ticket (branch + touches) and a planned overlap."""
    board = Board(load_project("webby").board_dir)
    held = board.create("held", status="in_progress", role="programmer", branch="koi/held",
                        touches=["src/a.py", "CHANGELOG.md"])
    other = board.create("other", status="planned", role="programmer", touches=["src/*.py"])
    shutil.rmtree(tmp_path / "repos" / "webby")  # the dashboard cannot see the repo
    return held, other


def test_every_get_endpoint_works_without_the_repo(web, home, tmp_path):
    held, other = _tickets(web, tmp_path)
    urls = ["/api/overview", "/api/actions", "/api/settings", "/api/projects/webby",
            "/api/projects/webby/settings", "/api/projects/webby/models", "/api/projects/webby/workflow",
            "/api/projects/webby/roles", "/api/projects/webby/roles/programmer",
            "/api/projects/webby/roles/programmer/diff", "/api/projects/webby/history",
            "/api/projects/webby/commits/" + "a" * 40]
    urls += [f"/api/projects/webby/tickets/{t}" for t in (held.id, other.id)]
    for url in urls:
        status, body = call(web + url)
        assert status != 500, (url, body)
        assert status in (200, 404), (url, status, body)
    status, body = call(web + f"/api/projects/webby/tickets/{other.id}")
    assert status == 200, body


def test_ticket_detail_without_repo_has_hints_and_no_warnings(web, home, tmp_path):
    held, other = _tickets(web, tmp_path)
    d = json.loads(call(web + f"/api/projects/webby/tickets/{other.id}")[1])
    assert d["id"] == other.id and d["text"] and d["warnings"] == []
    assert d["shares_with"] == {held.id: ["src/*.py"]}  # string overlap; CHANGELOG.md still counts as union


def test_shares_hint_still_found_by_string_overlap_without_repo(tmp_path):
    missing = tmp_path / "gone"
    held = SimpleNamespace(id="T-1", touches=["src/a.py", "CHANGELOG.md"])
    t = SimpleNamespace(id="T-2", touches=["src/a.py"])
    assert ops.effective_touches(missing, held) == ["src/a.py"]  # CHANGELOG.md is still a union file
    assert ops.effective_touches(missing, t) == ["src/a.py"]


def test_effective_touches_treats_unreadable_union_check_as_plain_file(tmp_path, monkeypatch):
    from koi import gitops

    def broken(repo, path):
        raise gitops.GitError("boom")

    monkeypatch.setattr(gitops, "is_union_file", broken)
    t = SimpleNamespace(touches=["src/a.py", "CHANGELOG.md", "src/*.py"])
    assert ops.effective_touches(tmp_path, t) == ["src/a.py", "src/*.py"]


def test_effective_touches_with_readable_repo_unchanged(tmp_path):
    repo = make_repo(tmp_path, "readable")
    (repo / ".gitattributes").write_text("gen.txt merge=union\n")
    t = SimpleNamespace(touches=["src/a.py", "CHANGELOG.md", "gen.txt"])
    assert ops.effective_touches(repo, t) == ["src/a.py"]


def test_failing_part_gives_warning_and_rest_of_ticket(web, home, tmp_path, monkeypatch):
    held, other = _tickets(web, tmp_path)

    def boom(*a, **k):
        raise OSError("repo gone")

    monkeypatch.setattr(ops, "shares_with", boom)
    status, body = call(web + f"/api/projects/webby/tickets/{other.id}")
    d = json.loads(body)
    assert status == 200, body
    assert d["id"] == other.id and d["shares_with"] == {}
    assert len(d["warnings"]) == 1 and "shared-file hints unavailable" in d["warnings"][0]
    assert "repo gone" in d["warnings"][0]
    assert d["text"] and "handoffs" in d and "runs" in d and "resolutions" in d


def test_history_falls_back_to_snapshot_when_git_cannot_read_repo(web, home, tmp_path, monkeypatch):
    from koi import gitops

    def unreadable(*a, **k):
        raise gitops.GitError("not a git repository")

    monkeypatch.setattr(gitops, "snapshot", unreadable)
    status, body = call(web + "/api/projects/webby/history")
    assert status == 200, body
    assert json.loads(body)["source"] in ("snapshot", "none")


def test_page_shows_ticket_warnings_in_drawer():
    from koi.web.server import STATIC

    html = page_source()
    assert "t.warnings" in html
