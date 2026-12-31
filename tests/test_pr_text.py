"""The text of a pull request: for an owner who does not know koi, in the repository's own template when it has one."""
from types import SimpleNamespace

import pytest

from conftest import git
from koi import pr_text
from test_engine import happy_agent, make_engine

T = SimpleNamespace(id="T-4", title="Round prices", meta={})
FORM = """<!--
# Description of this form
-->
## Description
<!-- what and why -->

## Type of change
- [ ] Bug fix

## How has this been tested?

## Checklist
- [ ] I ran the tests"""


def test_without_a_template():
    text = pr_text.body(T, "Prices are rounded.", ["Reviewed"])
    assert text.startswith("## What changed\n\nPrices are rounded.\n\n## How it was checked\n\n- Reviewed\n")
    assert "T-4" in text and "template" not in text


def test_the_template_is_kept_and_filled():
    text = pr_text.body(T, "Prices are rounded.", ["Reviewed"], FORM)
    assert "## Description\n\nPrices are rounded.\n<!-- what and why -->" in text
    assert "## How has this been tested?\n\n- Reviewed\n" in text
    assert "## What changed" not in text and "left for you" in text
    rest = text.replace("\n\nPrices are rounded.", "").replace("\n\n- Reviewed", "")
    assert rest.startswith(FORM) and "[x]" not in text


@pytest.mark.parametrize("form", ["- [ ] signed the CLA", "## What type of PR is this?\n\n## Test checklist"])
def test_a_template_without_a_place_for_them_comes_after_the_answers(form):
    text = pr_text.body(T, "W", ["C"], form)
    assert text.startswith(f"## What changed\n\nW\n\n## How it was checked\n\n- C\n\n{form}\n")


@pytest.mark.parametrize("name, found", [
    (".github/PULL_REQUEST_TEMPLATE.md", True), ("pull_request_template.md", True), ("docs/pull_request_template.txt", True),
    (".github/PULL_REQUEST_TEMPLATE/bug.md", False), ("notes.md", False)])
def test_where_the_template_is(repo, name, found):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_bytes("## Beschreibung f\xfcr uns\r\n".encode("latin-1"))
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "form", cwd=repo)
    assert pr_text.template(repo, "HEAD") == ("## Beschreibung für uns" if found else "")


def test_the_words_come_from_the_runs(cfg, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_verysecretvalue1")
    cfg.commands.verify = "make test"
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Round prices")

    def ran(role, status, summary):
        e.store.update_run(e.store.add_run(t.id, role, "m"), status=status, summary=summary)

    base = "refs/heads/main"
    assert "Round prices" in pr_text.for_ticket(cfg, e.store, t, base)
    ran("builder", "finished", "first try")
    ran("builder", "finished", "Rounds prices, asked by @alice; ghp_verysecretvalue1")
    ran("builder", "failed", "broke")
    ran("reviewer", "finished", "Looks right.")
    text = pr_text.for_ticket(cfg, e.store, t, base)
    assert "Rounds prices" in text and "first try" not in text and "broke" not in text
    assert "Looks right." in text and "make test" in text
    assert "@alice" not in text and "verysecret" not in text
