"""The usage windows table of the speed panel (a table on wide screens, stacked rows on phones) and the empty state."""
from koi.web import assets
from koi.web.assets import page_source
import re

from koi.web import server

HTML = page_source()
CSS = assets.css_bundle().decode()


def test_rows_stack_below_768_and_label_cells():
    m = re.search(r"@media \(max-width:767\.98px\)\{(.*?)\n\}", CSS, re.S)
    assert m, "stacked rows media query"
    body = m.group(1)
    assert "content:attr(data-label)" in body and "display:block" in body
    assert "table.rows thead{position:absolute" in body  # header kept for screen readers, not shown


def test_empty_state_uses_the_lily_pad():
    assert "function emptyState(" in HTML and "lilyPad()" in HTML
    assert 'emptyState("No tickets yet.")' in HTML
