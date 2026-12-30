"""House rules (T-471): the file, `koi create|set|edit|delete rule`, and the rules place of `koi get config`."""
import sys

import pytest

from koi import cli, config as config_mod, house_rules, paths, projects
from koi.house_rules import Rule


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def koi(*argv) -> int:
    return cli.main(["-p", "demo", "--no-input", *argv])


def write(text: str) -> None:
    paths.house_rules("demo").write_text(text)


def test_no_file_means_no_rules(proj):
    assert house_rules.load(proj) == ([], [])


def test_changes_keep_the_lines_a_person_wrote(proj):
    write("# Ours\n\nWhy: ask Ana.\n- one: First.\n  - a note\n- two: Second: with colon.\n\n")
    house_rules.add(proj, "three", "  Third.  ")
    house_rules.edit(proj, "one", "Changed.")
    house_rules.remove(proj, "two")
    assert paths.house_rules("demo").read_text() == "# Ours\n\nWhy: ask Ana.\n- one: Changed.\n  - a note\n- three: Third.\n"
    assert house_rules.load(proj) == ([Rule("one", "Changed."), Rule("three", "Third.")], [])


@pytest.mark.parametrize("name,text,error", [
    ("Bad", "x", "bad rule name"), ("a b", "x", "bad rule name"), ("a\n", "x", "bad rule name"),
    ("", "x", "bad rule name"), ("a" * 41, "x", "bad rule name"), ("one", "x", "exists already"),
    ("ok", " ", "needs a text"), ("ok", "a\nb", "one line"), ("ok", "a\u2028b", "one line"),
    ("ok", "x" * 301, "at most 300"),
])
def test_add_refuses(proj, name, text, error):
    write("- one: First.\n")
    with pytest.raises(ValueError, match=error):
        house_rules.add(proj, name, text)
    assert paths.house_rules("demo").read_text() == "- one: First.\n"


def test_limits_are_inclusive_and_the_21st_rule_is_refused(proj):
    for i in range(20):
        house_rules.add(proj, f"{i:040d}", "x" * 300)
    assert len(house_rules.load(proj)[0]) == 20 and not house_rules.load(proj)[1]
    with pytest.raises(ValueError, match="at most 20 rules"):
        house_rules.add(proj, "more", "x")


def test_bad_lines_are_skipped_and_can_be_repaired(proj):
    long = "y" * 301
    write(f"- ok: Fine.\n- Bad Name: x\n- just a note\n- ok: Again.\n- long: {long}\n- empty:\n")
    rules, problems = house_rules.load(proj)
    assert rules == [Rule("ok", "Fine.")]
    assert [p.split(" skipped")[0] for p in problems] == ["line 2", "line 3", "line 4", "line 5", "line 6"]
    house_rules.edit(proj, "long", "Short.")
    house_rules.remove(proj, "ok")  # both lines: the second one must not come to life
    assert house_rules.load(proj)[0] == [Rule("long", "Short.")]
    write("".join(f"- r{i}: x\n" for i in range(22)))
    rules, problems = house_rules.load(proj)
    assert len(rules) == 20 and len(problems) == 2


def test_unreadable_files_never_raise_and_are_never_damaged(proj):
    path = paths.house_rules("demo")
    path.write_bytes(b"- ok: Fine.\n# caf\xe9\n")
    assert house_rules.load(proj)[0] == [Rule("ok", "Fine.")]
    with pytest.raises(ValueError, match="not UTF-8"):
        house_rules.add(proj, "new", "x")
    assert path.read_bytes() == b"- ok: Fine.\n# caf\xe9\n"
    path.unlink()
    path.mkdir()
    rules, problems = house_rules.load(proj)
    assert rules == [] and "cannot read" in problems[0]
    assert koi("create", "rule", "new", "x") == 1


def test_violated_keeps_only_real_rule_names():
    rules = [Rule("a", "x"), Rule("b", "y")]
    assert house_rules.violated(["b", "nope", "a", "b", 3, None, ["a"]], rules) == ["b", "a"]
    assert house_rules.violated("a", rules) == house_rules.violated(None, rules) == house_rules.violated({"a": 1}, rules) == []


# ------------------------------------------------------------------ commands
def test_cli(proj, capsys):
    assert koi("get", "rules") == 0
    assert "no house rules yet" in capsys.readouterr().err
    assert koi("create", "rule", "one-text", "One function", "builds it.") == 0
    assert "added the house rule one-text" in capsys.readouterr().out
    assert koi("set", "rule", "one-text", "Changed.") == 0
    assert koi("create", "rule", "gone", "Soon.") == 0
    assert koi("delete", "rule", "gone") == 0
    capsys.readouterr()
    assert koi("get", "rules") == 0
    lines = capsys.readouterr().out.splitlines()
    assert [ln.split() for ln in lines] == [["NAME", "RULE"], ["one-text", "Changed."]]


def test_cli_errors(proj, capsys):
    assert koi("create", "rule", "Bad", "x") == 1
    assert "koi: bad rule name 'Bad'" in capsys.readouterr().err
    assert koi("set", "rule", "nope", "x") == koi("delete", "rule", "nope") == 1
    assert "no rule 'nope'" in capsys.readouterr().err
    assert koi("get", "rule", "a") == 1
    for verb, *argv in (["create"], ["create", "name"], ["set", "name"], ["delete"], ["delete", "a", "b"], ["edit"]):
        with pytest.raises(SystemExit) as e:
            koi(verb, "rule", *argv)
        assert e.value.code == 2


def test_edit_opens_the_text_and_checks_it(proj, monkeypatch, tmp_path, capsys):
    koi("create", "rule", "one-text", "One function builds it.")
    script = tmp_path / "ed.sh"
    monkeypatch.setenv("EDITOR", f"sh {script}")
    monkeypatch.delenv("VISUAL", raising=False)
    script.write_text('printf "Two lines\\nbecome one.\\n" > "$1"\n')
    capsys.readouterr()
    assert koi("edit", "rule", "one-text") == 0
    assert "changed the house rule one-text" in capsys.readouterr().out
    assert house_rules.load(proj)[0] == [("one-text", "Two lines become one.")]
    script.write_text(': > "$1"\n')
    assert koi("edit", "rule", "one-text") == 1 and "nothing was changed" in capsys.readouterr().err
    script.write_text("true\n")
    assert koi("edit", "rule", "one-text") == 0 and capsys.readouterr().out == "no changes\n"
    assert koi("edit", "rule", "nope") == 1 and "no rule 'nope'" in capsys.readouterr().err
    assert house_rules.load(proj)[0] == [("one-text", "Two lines become one.")]


def test_ls_names_bad_lines_on_stderr(proj, capsys):
    write("- ok: Fine.\n- Bad: x\n")
    assert koi("get", "rules") == 0
    out, err = capsys.readouterr()
    assert "ok" in out and "Bad" not in out
    assert "line 2 skipped: bad rule name 'Bad'" in err


def test_config_ls_shows_the_rules(proj, capsys):
    assert koi("get", "config", "--place", "rules") == 0
    assert "koi create rule NAME TEXT" in capsys.readouterr().out
    koi("create", "rule", "one-text", "One function builds it.")
    capsys.readouterr()
    assert koi("get", "config", "--place", "rules") == 0
    out = capsys.readouterr().out
    assert out.startswith("Rules: ") and "one-text  One function builds it." in out and "koi create rule" not in out
    assert koi("get", "config") == 0
    assert "one-text  One function builds it." in capsys.readouterr().out
