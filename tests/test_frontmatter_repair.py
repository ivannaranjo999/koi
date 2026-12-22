"""Lenient front matter: unquoted `a: b` values are recovered as text (T-376)."""
import pytest
import yaml

from koi import board, frontmatter


def test_unquoted_colon_value_is_kept_as_text():
    meta, body = board.parse("---\ntitle: X\nsplit_reason: T-101 part 2: storage, CLI and doctor\npriority: 1\n---\nb\n")
    assert meta["split_reason"] == "T-101 part 2: storage, CLI and doctor"
    assert (meta["title"], meta["priority"]) == ("X", 1)


def test_hash_and_quotes_recovered():
    meta, _ = board.parse("---\ntitle: Fix: the thing # not a comment? \"q\"\n---\n")
    assert meta["title"].startswith("Fix: the thing")


def test_valid_yaml_unchanged():
    assert frontmatter.repair_head("a: 1\nb: [x, y]\nc: 'q: r'") == ("a: 1\nb: [x, y]\nc: 'q: r'", [])


def test_truly_broken_keeps_original_error():
    with pytest.raises(yaml.YAMLError) as e:
        board.parse("---\ntitle: X\ndepends_on: [01\n---\n")
    assert e.value.problem_mark.line >= 1


@pytest.mark.parametrize("text", ["a: b", "x # y", "it's \"q\"", "- item", "* star", "&anchor", "yes", "null", "1.0",
                                  "multi\nline: x", "'", "# c"])
def test_render_parse_round_trip(text):
    meta, _ = board.parse(board.render({"title": text, "other": "a: b #c"}, "body\n"))
    assert meta["title"] == text and meta["other"] == "a: b #c"
