import re
from pathlib import Path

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
