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


def _slug(heading):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading.replace("`", "").replace("*", "")).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def test_links_between_docs_pages_and_to_their_headings_resolve():
    broken = []
    for page in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
        for link in re.findall(r"\]\(([^)\s:]*\.md(?:#[^)\s]+)?|#[^)\s]+)\)", page.read_text()):
            path, _, anchor = link.partition("#")
            target = page.parent / path if path else page
            heads = re.findall(r"^#+ (.+)$", target.read_text(), re.M) if target.is_file() else []
            if not target.is_file() or (anchor and anchor not in map(_slug, heads)):
                broken.append(f"{page.name}: {link}")
    assert broken == []


def test_docs_send_nobody_to_a_removed_dashboard_page():
    gone = re.compile(r"\b(Settings|Workflow|MCP|Models|Insights|Activity|Maintenance|Release|History) (tab|page|place)\b|Old pages")
    pages = [*(ROOT / "docs").glob("*.md"), *(ROOT / "src/koi/roles").glob("*.md"), *(ROOT / "src/koi/kai").glob("*.md"),
             ROOT / "README.md", ROOT / "DESIGN.md", ROOT / "CLAUDE.md"]
    assert [(p.name, m[0]) for p in pages for m in gone.finditer(p.read_text())] == []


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
    assert all(f"--tool {tool}" in commands for tool in ("claude", "codex", "copilot", "gemini", "local-ai"))


@pytest.mark.parametrize("command", _first_run_commands())
def test_first_run_commands_exist(command):
    cli._build_parser().parse_args(shlex.split(command)[1:])
