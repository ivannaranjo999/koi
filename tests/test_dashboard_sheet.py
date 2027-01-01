"""T-618: one look for all lists: what is opened or read as a list lies on the white sheet, Now stays on the page."""

import re

from koi.web import assets
from webpage import page_source

CSS = re.sub(r"/\*.*?\*/", "", assets.css_bundle().decode(), flags=re.S)
HTML = page_source()


def test_one_rule_paints_the_sheet_for_cards_rows_and_lists():
    assert ".paper,.tk,.qrow,#needs .na,.home .card{background:var(--card2);border-radius:var(--r);" in CSS


def test_summary_lists_lie_on_a_sheet_and_now_does_not():
    for ident in ("nextList", "doneList", "releasedList"):
        assert f'id="{ident}" class="homelist paper"' in HTML
    assert '<div class="paper"><div id="sumUsage">' in HTML
    assert 'id="nowList" class="homelist"' in HTML


def test_an_empty_list_has_no_sheet():
    assert ".homelist.paper:has(>[data-row=none]){padding:0;background:none}" in CSS
    assert ".paper:empty{display:none}" in CSS


def test_done_cards_are_the_same_card_with_softer_text():
    rules = re.findall(r"\.col\[data-st=done\] \.tk[^{]*\{([^}]*)\}", CSS)
    assert rules == ["color:var(--done-text)"]
