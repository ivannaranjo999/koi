"""Prose conflicts merged without AI: both sides kept, or None when they need judgement."""

import pytest

from conftest import git, settle
from test_conflicts import _events, _scenario, resolving_agent

from koi import docmerge

ROW = "| `kai/` | the kAI assistant: its home (`home.py`), the check (`guard.py`) and its start script (`session.sh`, `tmux.conf`), see [kAI](kai.md) |\n"
OURS = ("| `kai/` | the kAI assistant: its home (`home.py`), setup mode for `koi init` (`setup.py`), the check (`guard.py`) its start "
        "script (`session.sh`, `tmux.conf`), and the `koi` command inside it (`doctor.py`), see [kAI](kai.md) |\n")
THEIRS = ("| `kai/` | the kAI assistant: its home (`home.py`), the check (`guard.py`) its start script (`session.sh`, `tmux.conf`) "
          "and the terminal server on a unix socket (`term.py`, frames in `ws.py`), see [kAI](kai.md) |\n")
TOP = "# Title\n\n| a | b |\n| --- | --- |\n"


def test_two_additions_inside_one_table_row():
    """The real conflict that cost T-453 two resolver runs."""
    out = docmerge.merge(TOP + ROW + "\nend\n", TOP + OURS + "\nend\n", TOP + THEIRS + "\nend\n")
    assert out == TOP + (
        "| `kai/` | the kAI assistant: its home (`home.py`), setup mode for `koi init` (`setup.py`), the check (`guard.py`) its "
        "start script (`session.sh`, `tmux.conf`), and the `koi` command inside it (`doctor.py`) and the terminal server on a "
        "unix socket (`term.py`, frames in `ws.py`), see [kAI](kai.md) |\n") + "\nend\n"


def test_rows_and_sections_added_at_the_same_place_keep_both():
    assert docmerge.merge(TOP, TOP + "| 1 | x |\n", TOP + "| 2 | y |\n") == TOP + "| 1 | x |\n| 2 | y |\n"
    out = docmerge.merge("# T\n\nintro\n", "# T\n\nintro\n\n## A\n\nfirst\n", "# T\n\nintro\n\n## B\n\nsecond\n")
    assert out == "# T\n\nintro\n\n## A\n\nfirst\n\n## B\n\nsecond\n"


def test_missing_newline_at_the_end_does_not_join_lines():
    assert docmerge.merge("a\n", "a\nours", "a\ntheirs") == "a\nours\ntheirs"


def test_the_same_change_on_both_sides_is_kept_once():
    assert docmerge.merge("a\nb\nc\n", "a\nX\nc\nd\n", "a\nX\nc\n") == "a\nX\nc\nd\n"


@pytest.mark.parametrize("base, ours, theirs", [
    ("The limit is 3 tickets.\n", "The limit is 5 tickets.\n", "The limit is 4 tickets.\n"),  # contradiction
    ("koi is good\n", "koi is really good\n", "koi is very good\n"),  # rival wordings
    ("a\nold line here\nb\n", "a\nb\n", "a\nold line here, now longer\nb\n"),  # removed against changed
    ("a\n", "a\n- new option: on\n", "a\n- new option: on\n- more\n"),  # one addition in two versions
    ("```\nrun a\n```\n", "```\nrun a\nrun b\n```\n", "```\nrun a\nrun c\n```\n"),  # inside a code block
    ("one two three four five six\n", "seven eight nine ten six\n", "one two three four five six and more words\n"),  # rewritten
])
def test_what_needs_judgement_is_left_alone(base, ours, theirs):
    assert docmerge.merge(base, ours, theirs) is None
    assert docmerge.merge(base, theirs, ours) is None


def test_only_prose_files():
    assert docmerge.is_doc("docs/a.md") and docmerge.is_doc("X.RST")
    assert not docmerge.is_doc("requirements.txt") and not docmerge.is_doc("a.py")


def test_a_docs_conflict_merges_without_a_resolver(cfg, tmp_path):
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"docs/a.md": TOP + OURS}, {"docs/a.md": TOP + THEIRS},
                             start={"app.py": "x\n", "docs/a.md": TOP + ROW})
    e.merge(t)
    settle(e)
    assert e.board.get(t.id).status == "done" and e.runner.started == []
    text = git("show", "main:docs/a.md", cwd=remote)
    assert "doctor.py" in text and "term.py" in text and "<<<<" not in text
    assert any("resolution=auto" in m and "docs: both sides kept" in m for m in _events(e))


def test_a_docs_contradiction_still_goes_to_the_resolver(cfg, tmp_path):
    e, t, _ = _scenario(cfg, tmp_path, lambda role, spec: None, {"a.md": "limit 5\n"}, {"a.md": "limit 4\n"},
                        start={"app.py": "x\n", "a.md": "limit 3\n"})
    e.merge(t)
    settle(e)
    assert [r for r, _ in e.runner.started] == ["resolver"]
