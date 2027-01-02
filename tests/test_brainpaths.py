"""Moved files: brain maintenance finds their new path in git."""
import subprocess

import pytest

from koi import brainmaint as bm

BODY = "".join(f"def func_{i}():\n    return {i} * 1000\n" for i in range(30))


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                   check=True, capture_output=True)


class Env:
    def __init__(self, tmp_path):
        self.repo, self.brain = tmp_path / "repo", tmp_path / "brain"
        self.repo.mkdir()
        self.brain.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")

    def commit(self, files=None, remove=()):
        for p in remove:
            (self.repo / p).unlink()
        for p, text in (files or {}).items():
            (self.repo / p).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / p).write_text(text)
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "c")

    def note(self, *rows, extra=""):
        (self.brain / "Map.md").write_text(
            "---\nupdated: 2026-01-01\ntags: [m]\n---\n[[Map]]\n| path | purpose |\n| --- | --- |\n"
            + "".join(f"| `{p}` | does {p} |\n" for p in rows) + extra)

    def text(self):
        return (self.brain / "Map.md").read_text()

    def fix(self):
        return bm.fix(self.brain, self.repo, "2026-12-23")

    def missing(self):
        return bm.check(self.brain, self.repo, 60).missing_paths


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_bare_name_becomes_full_path_once(env):
    env.commit({"lib/parts/runs.py": BODY})
    env.note("runs.py", extra="\nHistory: `runs.py` was split.\n")
    assert env.fix() == ["Map: runs.py -> lib/parts/runs.py"]
    text = env.text()
    assert "| `lib/parts/runs.py` | does runs.py |" in text and "updated: 2026-12-23" in text
    assert "History: `runs.py` was split." in text  # only file tables are corrected
    assert env.missing() == [] and env.fix() == [] and env.text() == text


def test_ambiguous_name_stays_a_warning(env):
    env.commit({"a/runs.py": BODY, "b/runs.py": BODY})
    env.note("runs.py")
    before = env.text()
    assert env.fix() == [] and env.text() == before
    assert env.missing() == ["Map: runs.py"]


def test_partial_path_prefers_the_matching_folder(env):
    env.commit({"src/web/api.py": BODY, "src/cli/api.py": BODY})
    env.note("web/api.py")
    env.fix()
    assert "`src/web/api.py`" in env.text()


def test_renames_are_followed_over_several_commits(env):
    env.commit({"old/a.py": BODY})
    env.commit({"mid/b.py": BODY}, remove=["old/a.py"])
    env.commit({"new/c.py": BODY + "x = 1\n"}, remove=["mid/b.py"])
    env.note("old/a.py")
    assert env.fix() == ["Map: old/a.py -> new/c.py"]


def test_split_names_every_part(env):
    lines = BODY.splitlines(keepends=True)
    env.commit({"one.py": BODY, "two.py": BODY.replace("func", "other")})
    env.commit({"p/small.py": "".join(lines[:12]), "p/noise.py": "print('unrelated')\n"}, remove=["one.py"])
    two = BODY.replace("func", "other").splitlines(keepends=True)
    env.commit({"q/x.py": "".join(two[:30]), "q/y.py": "".join(two[30:])}, remove=["two.py"])
    env.note("one.py", "two.py")
    assert env.fix() == ["Map: one.py -> p/small.py", "Map: two.py -> q/x.py, q/y.py"]
    assert "| `p/small.py` | does one.py |" in env.text()
    assert "| `q/x.py`, `q/y.py` | does two.py |" in env.text()
    assert env.missing() == [] and env.fix() == []


def test_deleted_file_is_not_mistaken_for_an_older_namesake(env):
    env.commit({"src/util.py": BODY, "tests/util.py": "print('something else')\n"})
    env.commit(remove=["src/util.py"])
    env.note("src/util.py")
    assert env.fix() == ["Map: removed src/util.py (deleted in git)"]
    assert "tests/util.py" not in env.text() and "src/util.py" not in env.text()


def test_file_that_lives_on_another_branch_is_left_alone(env):
    env.commit({"src/x.py": BODY})
    _git(env.repo, "checkout", "-q", "-b", "next")
    env.commit({"lib/x.py": BODY}, remove=["src/x.py"])
    _git(env.repo, "checkout", "-q", "main")
    env.note("lib/x.py")
    env.fix()
    assert env.missing() == ["Map: lib/x.py"]


def test_placeholder_row_of_the_new_path_is_dropped(env):
    env.commit({"src/new.py": BODY})
    env.note("new.py", extra=f"\n{bm.SECTION}\n| path | purpose |\n| --- | --- |\n| `src/new.py` | {bm.PLACEHOLDER} |\n")
    env.fix()
    assert env.text().count("src/new.py") == 1
    assert bm.attention(bm.check(env.brain, env.repo, 60), env.brain) == []


def test_missing_folder_and_outside_paths_stay_warnings(env):
    env.commit({"src/a.py": BODY})
    env.note("gone/", "../a.py")
    env.fix()
    assert env.missing() == ["Map: gone/", "Map: ../a.py"]
