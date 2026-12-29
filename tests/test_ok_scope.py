"""Which changes after an OK make koi ask again: the rule and the git comparison (T-578)."""

import pytest

from koi import gates, gitcore, gitmerge, ok_scope

from conftest import git


@pytest.mark.parametrize("path, kind", [
    ("tests/test_a.py", "tests"), ("tests/page.html", "tests"), ("pkg/tests/helpers.py", "tests"),
    ("web/a.spec.ts", "tests"), ("src/conftest.py", "tests"),
    ("docs/workflow.md", "docs"), ("README.md", "docs"), ("pkg/readme.rst", "docs"), ("CHANGELOG", "docs"),
    ("CONTRIBUTING.md", "docs"),
    ("src/app.css", ""), ("src/app.py", ""), ("docs/index.html", ""), ("templates/test_results.html", ""),
    ("docs/shot.png", ""), ("content/about.md", ""), ("index.md", ""), ("src/roles/builder.md", ""),
    ("requirements.txt", ""), ("changelog.py", ""),
])
def test_only_tests_and_project_docs_are_unseen(path, kind):
    assert ok_scope.unseen(path) == kind
    assert bool(ok_scope.kept(["tests/test_a.py", path])) == bool(kind)


def test_sentences():
    assert ok_scope.kept(None) == ""
    assert "nothing" in ok_scope.kept([])
    assert ok_scope.kept(["docs/a.md", "tests/a.py"]) == "only docs and tests changed (docs/a.md, tests/a.py)"
    assert ok_scope.changed_line("G1", ["a.py", "tests/a.py", "b\n.css"]) == "Changed since your last OK (G1): b.css, a.py"
    assert ok_scope.changed_line("G1", [f"{i}.py" for i in range(5)]).endswith("0.py, 1.py, 2.py and 2 more")
    assert ok_scope.changed_line("G1", ["tests/a.py"]) == "Since your last OK (G1): only tests changed (tests/a.py)"
    assert "could not compare" in ok_scope.changed_line("G1", None)


def test_the_last_ok_is_carried_through_later_questions():
    first = {**gates.new_gate(None, "approve", [], 1, "x", "abc"), "state": "approved"}
    second = {**gates.new_gate(first, "approve", [], 2, "x", "def"), "state": "answered"}
    third = gates.new_gate(second, "approve", [], 3, "x", "fed")
    assert third["ok"] == {"id": "G1", "stage": "approve", "head": "abc"} and third["id"] == "G3"
    assert gates.last_ok({"id": "G1", "state": "open"}) is None
    assert gates.last_ok({"id": "G1", "state": "approved", "stage": "a"})["head"] is None  # from before koi kept it


@pytest.fixture
def work(tmp_path):
    """`main` with one file, and branch `t` with the approved commit; returns (repo, commit(files, branch), sha)."""
    r = tmp_path / "r"
    r.mkdir()
    git("init", "-q", "-b", "main", cwd=r)
    git("config", "user.name", "x", cwd=r)
    git("config", "user.email", "x@example.com", cwd=r)

    def commit(branch, **files):
        git("checkout", "-q", branch, cwd=r)
        for name, text in files.items():
            (r / f"{name}.txt").write_text(text)
        git("add", ".", cwd=r)
        git("commit", "-q", "-m", "x", cwd=r)
        return git("rev-parse", "HEAD", cwd=r).strip()

    (r / "seed").write_text("x")
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "seed", cwd=r)
    commit("main", page="a\nb\nc\nd\ne\nf\n")
    git("branch", "t", cwd=r)
    return r, commit, commit("t", page="A\nb\nc\nd\ne\nf\n")


def test_work_that_came_in_does_not_count(work):
    r, commit, old = work
    commit("main", page="a\nb\nc\nd\ne\nF\n", other="new\n")
    assert gitmerge.changed_since(r, old, "t", "main") == []  # not merged into the branch yet
    git("checkout", "-q", "t", cwd=r)
    git("merge", "-q", "--no-edit", "main", cwd=r)
    assert (r / "page.txt").read_text() == "A\nb\nc\nd\ne\nF\n"
    assert gitmerge.changed_since(r, old, "t", "main") == []
    commit("t", own="1\n")
    assert gitmerge.changed_since(r, old, "t", "main") == ["own.txt"]
    commit("t", other="undone\n")  # a change of what came in is the ticket's own
    assert gitmerge.changed_since(r, old, "t", "main") == ["other.txt", "own.txt"]


def test_a_solved_conflict_counts_as_changed(work):
    r, commit, old = work
    commit("main", page="Z\nb\nc\nd\ne\nf\n")
    git("checkout", "-q", "t", cwd=r)
    git("merge", "-q", "-s", "ours", "--no-edit", "main", cwd=r)
    commit("t", page="AZ\nb\nc\nd\ne\nf\n")
    assert gitmerge.changed_since(r, old, "t", "main") == ["page.txt"]


def test_a_failed_comparison_raises(work):
    r, _, old = work
    for args in (("0" * 40, "t", "main"), (old, "gone", "main"), (old, "t", "gone")):
        with pytest.raises(gitcore.GitError):
            gitmerge.changed_since(r, *args)
