"""koi's help is one screen, and the lists made from the verb table are complete (T-613)."""
import contextlib
import io
from pathlib import Path

import pytest

from koi import cli
from koi.commands import cli_help
from koi.kai import home, inside
from koi.things import __main__ as things_main, markdown, table

DOCS = Path(__file__).resolve().parents[1] / "docs"


def shown(*argv) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit) as e:
        cli.main([*argv, "-h"])
    assert e.value.code == 0
    return out.getvalue()


def test_the_help_fits_on_one_screen():
    lines = shown().splitlines()
    assert len(lines) <= 24 and max(map(len, lines)) <= 80


def test_the_help_names_every_command():
    cli._build_parser()
    commands = {name.split()[0] for name in cli._SUBS} - {"smoke"}
    names = cli_help.command_names()
    assert set(names) == commands and len(names) == len(commands)
    assert commands - set(table.verbs()) <= inside.WORKS | inside.HOST


@pytest.mark.parametrize("verb", table.verbs())
def test_a_verb_lists_its_things(verb):
    text = shown(verb)
    assert all(f"\n  {thing.word(verb)}" in text for thing in table.with_verb(verb))
    assert max(map(len, text.splitlines())) <= 80


def test_no_example_breaks_in_the_middle(monkeypatch):
    monkeypatch.setenv("COLUMNS", "60")
    for thing in table.things():
        for verb, entry in thing.verbs.items():
            lines = shown(verb, thing.word(verb)).splitlines()
            assert all(f"  {example}" in lines for example in entry.examples), (verb, thing.name)


def test_docs_have_the_table_of_the_code(capsys):
    page = (DOCS / "cli.md").read_text()
    assert things_main.main(["--markdown"]) == 0
    wanted = capsys.readouterr().out
    assert wanted == markdown.docs_table() and wanted in page, \
        "run: python3 -m koi.things --markdown and paste it into docs/cli.md"
    assert all(f"`koi {name}" in page for name in cli_help.command_names() if name not in table.verbs())
    assert things_main.main([]) == 2


def test_the_brief_says_what_works_in_the_container():
    brief = home.brief_text([])
    assert "{{" not in brief
    refused = brief.split("Only the human can run these", 1)[1].split("\n## ", 1)[0]
    assert all(f"`koi {c}`" in refused for c in inside.HOST)
    for thing in table.things():
        for verb, entry in thing.verbs.items():
            line = next((x for x in refused.splitlines() if x.startswith(f"- `koi {verb}`:")), "")
            assert (f"`{thing.word(verb)}`" in line) is not entry.in_kai, (verb, thing.name)
