"""T-585: the older command names are gone, without an alias or a hint, and koi itself uses none of them."""
import re
from pathlib import Path

import pytest

from koi import cli

ROOT = Path(__file__).resolve().parents[1]
OLD = ("goal", "new", "queue", "done", "move", "actions", "jobs", "skills", "service", "image", "brain", "issues",
       "ci-check", "uninstall")
# `koi done`, `koi -p NAME done`, `"$KOI_BIN" done`; prose such as "the koi image has node" does not match.
_NAMES = "|".join(OLD)
_GLOBAL = r"(?: (?:-p|--project)[ =](?:\{[^}]*\}|\S+)| --no-input)*"
WRITTEN = re.compile(rf"""(?:[`'"(]|&& |: |^\s*(?:\$ )?)koi{_GLOBAL} (?:{_NAMES})(?![\w-])"""
                     rf"""|\$\{{?KOI(?:_BIN)?\}}?"?{_GLOBAL} (?:{_NAMES})(?![\w-])""", re.M)
# ["koi", "done"], [sys.executable, "-m", "koi", "done"], [*koi_command(x), "done"]
ARGV = re.compile(rf"""(?:"koi"|koi_command\([^)]*\)), *"(?:{_NAMES})\"""")


@pytest.mark.parametrize("name", OLD)
def test_an_old_name_is_an_unknown_command(name, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main([name, "x"])
    assert e.value.code == 2
    err = capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["nope", "x"])
    assert "commands:" in err
    drop_guess = lambda text: re.sub(r", maybe you meant [^\n]*", "", text)  # argparse of Python 3.14+, for any typo
    assert drop_guess(err).replace(name, "nope", 1) == drop_guess(capsys.readouterr().err)


@pytest.mark.parametrize("text, found", [
    ("run `koi done T-1`", True), ('f"koi -p {cfg.name} jobs run x"', True), ("a && koi queue", True), ('"$KOI_BIN" image build', True),
    ("fix: koi service install", True), ("koi goal x", True), ("The koi image has node", False), ("`koi system image build`", False),
    ("`koi new-thing`", False), ("`koi job run x`", False)])
def test_the_scan_finds_a_command(text, found):
    assert bool(WRITTEN.search(text)) is found


def test_koi_uses_and_documents_no_old_name():
    files = [p for d in ("src", "docs", "scripts") for p in (ROOT / d).rglob("*")
             if p.is_file() and p.suffix in {".py", ".md", ".js", ".html", ".sh", ".yaml", ".yml", ".txt", ""}]
    files += [ROOT / n for n in ("install.sh", "README.md", "DESIGN.md", "CLAUDE.md")]
    assert len(files) > 200
    bad = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        for m in [*WRITTEN.finditer(text), *ARGV.finditer(text)]:
            bad.append(f"{p.relative_to(ROOT)}:{text.count(chr(10), 0, m.end()) + 1}: {m[0].strip()}")
    assert not bad, "\n".join(bad)
