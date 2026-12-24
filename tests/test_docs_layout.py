import re
import shlex
from pathlib import Path

import pytest

from koi import cli

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text()


def _linked():
    return set(re.findall(r"\]\((docs/[\w.-]+\.md)(?:#[\w-]*)?\)", README))


def test_readme_is_short():
    assert len(README.splitlines()) <= 200


def test_readme_doc_links_resolve():
    assert all((ROOT / link).is_file() for link in _linked())


def test_every_docs_page_is_linked():
    pages = {f"docs/{p.name}" for p in (ROOT / "docs").glob("*.md")}
    assert pages - _linked() == set()


def test_docs_pages_stay_small():
    for p in (ROOT / "docs").glob("*.md"):
        assert len(p.read_text().splitlines()) <= 400, p.name


def _first_run_commands():
    """Every `koi ...` command of the quick start and of the first-run section, in blocks and in the tables."""
    guide = (ROOT / "docs" / "getting-started.md").read_text()
    text = "".join(page.split(f"\n## {title}", 1)[1].split("\n## ", 1)[0]
                   for page, title in ((README, "Quick start"), (guide, "First run")))
    return sorted({c.strip() for c in re.findall(r"(?:^|`|&& )(koi [^`#\n]+)", text, re.M)})


def test_first_run_shows_every_tool():
    commands = " ".join(_first_run_commands())
    assert all(f"--tool {tool}" in commands for tool in ("claude", "codex", "local-ai"))


@pytest.mark.parametrize("command", _first_run_commands())
def test_first_run_commands_exist(command):
    cli._build_parser().parse_args(shlex.split(command)[1:])
