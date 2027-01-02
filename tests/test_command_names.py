"""Every `koi ...` command a text of koi names exists: the real parser and the verb table know its words (T-606)."""
import argparse
import functools
import re
import shlex
from pathlib import Path

import pytest

from koi import cli
from koi.things import table

ROOT = Path(__file__).resolve().parents[1]
SUFFIXES = {".py", ".md", ".js", ".html", ".sh", ".yaml", ".yml", ".txt", ""}
_GLOBAL = r"(?: (?:-p|--project)[ =](?:\{\{?[^}]*\}\}?|\S+)| --no-input)*"
_REST = rf"{_GLOBAL}(?P<rest>(?: [^\s`|·]+){{1,3}})"
# Always a command: `koi x`, "$KOI_BIN" x, and a line of a shell example that starts with `$ koi x` or `koi x`.
SURE = re.compile(rf"""(?:`|^\s*\$ |&& )koi{_REST}|\$\{{?KOI(?:_BIN)?\}}?"?{_REST.replace("rest", "rest2")}""", re.M)
# Text such as "fix: koi x T-3" or "koi x --all": a command only when something no sentence has follows the word,
# so "koi stopped" and "the koi image" are prose.
LIKELY = re.compile(rf"""(?:["'(:;,|→]\s?|do {{2,}}|run |see |See |or |more: )koi(?={_GLOBAL} [a-z][\w-]*(?:(?: [a-z][\w-]*)? (?:--?\w|T-?\d|\{{(?:[^}}]*[^\w}}])?t?id\}})| (?:TICKET|NAME|RUN|THING|KEY|ROLE|PATH)\b))"""
                    rf"""{_REST}""")
# ["koi", "x", ...], [sys.executable, "-m", "koi", "x"], [*koi_command(x), "x"]
ARGV = re.compile(r"""(?:(?:\[|"-m", )"koi"|koi_command\([^)]*\))(?P<rest>(?:, *"[^"]*")+)""")


def _choices(parser: argparse.ArgumentParser) -> argparse.Action | None:
    """The argument of a parser that takes one of a few words, when it is the first."""
    first = next((a for a in parser._actions if not a.option_strings), None)
    return first if first is not None and first.choices else None


def _word(text: str) -> str:
    """A written word without what stands around it; "" for a placeholder, `...` or the end of the text."""
    word = text.strip("\\").split("\\")[0].rstrip(".,;:!?")
    word = re.split(r"[\"')(\[\]]", word)[0]
    word = re.split(r"[|/]", word)[0]
    if not re.fullmatch(r"-{0,2}[A-Za-z][\w-]*|\d+", word) or re.fullmatch(r"[A-Z_-]+|T-[xN]+", word):
        return ""
    return word


@functools.lru_cache(1)
def _koi() -> argparse.ArgumentParser:
    return cli._build_parser()


def unknown(words: list[str]) -> str | None:
    """The first word koi does not know, or None."""
    parser = _koi()
    for i, word in enumerate(words):
        if not word:
            return None  # a placeholder: anything may follow
        if word.startswith("-"):
            known = [o for a in parser._actions for o in a.option_strings]
            return None if word in known else word
        if i == 1 and words[0] in table.verbs():
            thing = table.find(word)
            return None if thing and words[0] in thing.verbs else word
        choices = _choices(parser)
        if choices is None:
            return None  # free text: an idea, a ticket id
        if word not in choices.choices:
            return word
        if not isinstance(choices, argparse._SubParsersAction):
            return None
        parser = choices.choices[word]
    return None


def commands(text: str, kind: str = ""):
    """(position, words) of every command in a text; `kind`: the suffix of its file."""
    if kind == ".js":
        text = text.replace("`", '"')  # there a backtick only quotes a string
    for m in [*SURE.finditer(text), *LIKELY.finditer(text)]:
        rest = m["rest"] or m.groupdict().get("rest2")
        yield m.start(), [_word(w) for w in rest.split()]
    for m in ARGV.finditer(text) if kind == ".py" else ():
        words = shlex.split(m["rest"].replace(",", " "))
        while words[:1] in (["-p"], ["--project"]):
            words = words[2:]
        yield m.start(), words[:3]


def bad(text: str, kind: str = "") -> list[tuple[int, str]]:
    found = [(at, words, unknown(words)) for at, words in commands(text, kind)]
    return [(at, f"koi {' '.join(words)}: {what}") for at, words, what in found if what]


@pytest.mark.parametrize("text", [
    "run `koi nope T-1`", 'f"koi -p {cfg.name} nope {tid}"', "a && koi nope", '"$KOI_BIN" nope build', "fix: koi nope --all",
    "$ koi nope", 'print("koi nope T-3")', "`koi get tikets`", "`koi get nope`", "`koi describe runs`", "`koi show T-3`",
    "`koi logs --nope`", "`koi describe usage`", "`koi run nope`", "`koi system`", "`koi job`", "`koi set nope`", "`koi run usage`", '["koi", "nope"]', '[*koi_command(x), "nope", "y"]',
    '["koi", "-p", "demo", "get", "nope"]', "do       koi nope {t.id}", "more: koi nope T-3 -n 20",
    "see `koi show`", "`koi show`, then"])
def test_the_scan_finds_a_command_that_does_not_exist(text):
    assert bad(text, ".py")


@pytest.mark.parametrize("text", [
    "The koi image has node", '"koi stopped"', "Note: koi will restart", "`koi`", "`koi get`", "`koi get T-3`", "`koi get {tid}`",
    "`koi get tickets -o json`", "`koi describe TICKET`", "`koi -p {name} approve {tid} G1`", "`koi COMMAND -h`",
    "`koi idea \"nope\"`", "`koi describe project`", "`koi run digest`", "`koi get release`", "`koi retry`", "`koi run job tidy`", "`koi run image`", "`koi uninstall`", "`koi run ci-check`", "`koi get config|set KEY`", '["koi", "up", "-d"]'])
def test_the_scan_leaves_prose_and_real_commands_alone(text):
    assert not bad(text, ".py")


def _files() -> list[Path]:
    """Every file with texts of koi."""
    files = [p for d in ("src", "docs", "scripts") for p in (ROOT / d).rglob("*")
             if p.is_file() and p.suffix in SUFFIXES and "__pycache__" not in p.parts]
    files += [ROOT / n for n in ("install.sh", "README.md", "DESIGN.md", "CLAUDE.md")]
    assert len(files) > 200
    return files


# koi and kAI as names. Not one: a variable (`KOI_HOME`, `$KOI`, `KAI=`), a header (`X-Koi-Token`).
WRONG_NAME = re.compile(r"(?<![\w$-])(?<!\$\{)(?:Koi|KOI|Kai|KAI)(?![\w=-])")


@pytest.mark.parametrize("text, wrong", [
    ("Koi red marks it", True), ("ask Kai", True), ("KOI's docs", True), ("koi and kAI", False), ("X-Koi-Token", False),
    ("$KOI up -d", False), ("${KOI} up", False), ("KOI=koi", False), ("KOI_HOME", False)])
def test_the_name_check_knows_names_from_variables(text, wrong):
    assert bool(WRONG_NAME.search(text)) is wrong


def test_koi_and_kai_are_written_one_way():
    """koi is lower case, also at the start of a sentence; its assistant is kAI (T-613)."""
    found = []
    for p in _files():
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if WRONG_NAME.search(line):
                found.append(f"{p.relative_to(ROOT)}:{n}: {line.strip()[:100]}")
    assert not found, "\n".join(found)


def test_every_command_koi_names_exists():
    files = _files()
    found, seen = [], 0
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        seen += sum(1 for _ in commands(text, p.suffix))
        found += [f"{p.relative_to(ROOT)}:{text.count(chr(10), 0, at) + 1}: {what}" for at, what in bad(text, p.suffix)]
    assert seen > 500  # the scan really reads the texts
    assert not found, "\n".join(found)
