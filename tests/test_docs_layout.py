import re
import shlex
from pathlib import Path

import pytest

from koi import cli

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text()


GROUPS = {"start": "Start here", "howto": "How to", "reference": "Reference", "internals": "How it works"}
INDEX = (ROOT / "docs" / "index.md").read_text()


def _linked():
    """The docs pages that README.md or docs/index.md link."""
    readme = re.findall(r"\]\((docs/[\w.-]+\.md)(?:#[\w-]*)?\)", README)
    index = re.findall(r"\]\(([\w.-]+\.md)(?:#[\w-]*)?\)", INDEX)
    return {*readme, *(f"docs/{name}" for name in index)}


def _front_matter(page):
    """The front matter of a page as text fields, or None for a page not converted yet."""
    text = page.read_text()
    if not text.startswith("---\n"):
        return None
    head = text[4:].split("\n---\n", 1)[0]
    return {key: value.strip() for key, _, value in (line.partition(":") for line in head.splitlines())}


def _ruled():
    pages = [(p, _front_matter(p)) for p in sorted((ROOT / "docs").glob("*.md"))]
    return [(p, meta) for p, meta in pages if meta is not None]


def test_pages_with_front_matter_follow_the_page_rules():
    for page, meta in _ruled():
        assert meta.get("title") and meta.get("description"), page.name
        assert meta.get("group") in GROUPS, page.name
        assert len(page.read_text().splitlines()) <= 120, page.name
        assert page.stat().st_size <= 6144, page.name


def test_the_start_pages_and_the_index_have_front_matter():
    names = {p.name for p, _ in _ruled()}
    assert names >= {p.name for p in (ROOT / "docs").glob("getting-started*.md")} | {"index.md"}


def test_the_index_lists_every_page_in_its_group():
    sections = dict(part.split("\n", 1) for part in INDEX.split("\n## ")[1:])
    assert list(sections) == list(GROUPS.values())
    listed = [name for body in sections.values() for name in re.findall(r"\]\(([\w.-]+\.md)\)", body)]
    assert sorted(listed) == sorted(p.name for p in (ROOT / "docs").glob("*.md") if p.name != "index.md")
    for page, meta in _ruled():
        if page.name != "index.md":
            assert f"({page.name})" in sections[GROUPS[meta["group"]]], page.name


def test_design_is_at_most_two_pages():
    design = ROOT / "DESIGN.md"
    assert len(design.read_text().splitlines()) <= 120 and design.stat().st_size <= 6144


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
