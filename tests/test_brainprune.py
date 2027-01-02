"""Brain upkeep takes deleted files out of the map notes, and only those git really shows as deleted (T-683)."""
import pytest

from koi import brainmaint as bm, brainprune

from test_brainpaths import BODY, Env, _git

OTHER = "".join(f"value_{i} = 'something else {i}'\n" for i in range(30))


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    e.commit({"src/keep.py": BODY, "src/old.py": OTHER})
    return e


def test_only_what_git_shows_as_deleted_goes(env):
    env.commit({"src/moved.py": BODY.replace("func", "moved"), "src/back.py": OTHER.replace("value", "back")})
    env.commit({"lib/moved.py": BODY.replace("func", "moved")}, remove=["src/moved.py", "src/old.py", "src/back.py"])
    _git(env.repo, "checkout", "-q", "-b", "ticket")
    env.commit({"src/new.py": "n = 1\n" * 5, "src/back.py": "b = 1\n" * 5})
    _git(env.repo, "checkout", "-q", "main")
    env.note("src/keep.py", "src/old.py", "src/moved.py", "src/new.py", "src/back.py", "src/never.py",
             extra="\nHistory: `src/old.py` went with T-1.\n")
    assert env.fix() == ["Map: removed src/old.py (deleted in git)", "Map: src/moved.py -> lib/moved.py"]
    text = env.text()
    assert "updated: 2026-12-23" in text and "does src/old.py" not in text
    assert "History: `src/old.py` went with T-1." in text
    assert env.missing() == ["Map: src/new.py", "Map: src/back.py", "Map: src/never.py"]
    assert env.fix() == [] and env.text() == text


def test_branch_that_only_still_has_its_old_copy_does_not_hold_the_row(env):
    _git(env.repo, "branch", "merged")
    _git(env.repo, "checkout", "-q", "-b", "stale")
    env.commit({"src/else.py": "x = 1\n"})
    _git(env.repo, "checkout", "-q", "-b", "edits", "main")
    env.commit({"src/keep.py": BODY + "more = 1\n"})
    _git(env.repo, "checkout", "-q", "main")
    env.commit(remove=["src/old.py", "src/keep.py"])
    env.note("src/old.py", "src/keep.py")
    assert env.fix() == ["Map: removed src/old.py (deleted in git)"]
    assert env.missing() == ["Map: src/keep.py"]  # merging `edits` may bring it back


def test_branch_without_common_history_counts_whole(env):
    _git(env.repo, "checkout", "-q", "--orphan", "pages")
    env.commit({"src/page.py": "page = 1\n"})
    _git(env.repo, "checkout", "-q", "main")
    env.commit(remove=["src/old.py"])
    env.note("src/keep.py", "src/old.py")
    assert env.fix() == [] and env.missing() == ["Map: src/old.py"]


def test_file_missing_only_in_the_working_tree_stays(env):
    env.note("src/old.py")
    _git(env.repo, "rm", "-q", "src/old.py")
    assert env.fix()[:1] != ["Map: removed src/old.py (deleted in git)"] and "does src/old.py" in env.text()


def test_moved_and_later_deleted_file_goes(env):
    env.commit({"lib/b.py": OTHER}, remove=["src/old.py"])
    env.commit(remove=["lib/b.py"])
    env.note("src/keep.py", "src/old.py")
    assert env.fix() == ["Map: removed src/old.py (deleted in git)"]


def test_several_later_namesakes_are_ambiguous(env):
    env.commit(remove=["src/old.py"])
    env.commit({"a/old.py": BODY, "b/old.py": BODY})
    env.note("src/old.py")
    env.fix()
    assert env.missing() == ["Map: src/old.py"]


def test_git_that_cannot_list_the_branches_removes_nothing(env, monkeypatch):
    env.commit(remove=["src/old.py"])
    env.note("src/keep.py", "src/old.py")
    monkeypatch.setattr(bm.brainpaths, "on_branches", lambda repo: None)
    assert env.fix() == [] and env.missing() == ["Map: src/old.py"]


def test_plain_list_of_paths_loses_the_entry_but_keeps_other_lists(env):
    env.commit(remove=["src/old.py"])
    env.note("src/keep.py", extra="\n- `src/old.py`\n- `src/keep.py`, `src/old.py`\n- `src/old.py` was the first one\n"
                                  "- `src/old.py`\n  - why it went\n```\n- `src/old.py`\n```\n")
    assert env.fix() == ["Map: removed src/old.py (deleted in git)"]
    assert env.text().endswith("\n\n- `src/keep.py`\n- `src/old.py` was the first one\n- `src/old.py`\n"
                               "  - why it went\n```\n- `src/old.py`\n```\n")
    assert env.fix() == []


@pytest.mark.parametrize("cell, want", [
    ("`a.py`, `b.py`", "`b.py`"), ("`b.py`, `a.py`", "`b.py`"), ("`b.py` / `a.py` / `c.py`", "`b.py` / `c.py`"),
    ("`a.py` (tests), `b.py`", "`b.py`"), ("`b.py`, `a.py` (tests), `c.py`", "`b.py`, `c.py`"),
    ("`b.py`, `a.py` and `c.py`", "`b.py` and `c.py`"), ("`a.py` `b.py`", "`b.py`"),
    ("`a.py`", None), ("`a.py` (old)", None), ("`a.py`, `a.py`", None), ("`run()` `a.py`", "`run()`")])
def test_cell_keeps_what_is_still_there(cell, want):
    got = brainprune.rewrite(f"x\n| {cell} | does \\| `a.py` |\ny", {"a.py": ()}).split("\n")
    if want is None:
        assert got == ["x", "y"]
    else:
        assert got[1].split("|")[1].split() == want.split() and got[1].endswith("| does \\| `a.py` |")


def test_path_that_the_cell_already_names_is_not_repeated():
    assert brainprune.rewrite("| `a.py`, `b.py` | x |", {"a.py": ["b.py"]}) == "| `b.py` | x |"
    assert brainprune.rewrite("| `a.py`, `b.py` | x |", {"a.py": ["b.py", "c.py"]}) == "| `c.py`, `b.py` | x |"
