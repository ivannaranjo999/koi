"""T-259: Activity and Insights views share one list-row component (table on wide screens, stacked rows on phones)."""
from koi.web import assets
from koi.web.assets import page_source
import re

from koi.web import server

HTML = page_source()
CSS = assets.css_bundle().decode()


def test_views_use_the_shared_rows_component():
    assert "function rowsTable(" in HTML
    for heads in ('["run","ticket","role","model","outcome","cost","turns","age",""]',
                  '["commit","message","author","age"]',
                  '["role","tool","model","complexity","risk","runs (judged/total)","success","avg cost","avg tokens"]',
                  '["role","size","risk","model","effort","runs (judged/total)","success","sent back","avg cost","avg tokens"]',
                  '["role","complexity","risk","would pick now","effort","why"]'):  # Maintenance uses routine cards (T-263)
        assert f"rowsTable({heads}" in HTML, heads  # every column that existed is still there
    assert 'setAttribute("data-label"' in HTML


def test_rows_stack_below_768_and_label_cells():
    m = re.search(r"@media \(max-width:767\.98px\)\{(.*?)\n\}", CSS, re.S)
    assert m, "stacked rows media query"
    body = m.group(1)
    assert "content:attr(data-label)" in body and "display:block" in body
    assert "table.rows thead{position:absolute" in body  # header kept for screen readers, not shown


def test_meters_fill_on_view_and_show_the_number():
    assert "function miniMeter(" in HTML and '"mbar fillview"' in HTML and 'role:"meter"' in HTML
    assert 'class:"mval"' in HTML  # the value is readable at once, not only the bar


def test_empty_states_use_pond_shapes_and_overhead_stays_conditional():
    assert "function emptyState(" in HTML and 'class:"ripples"' in HTML
    assert 'emptyState("No agent runs yet."' in HTML
    assert "if (!s){ box.hidden = true; return; }" in HTML  # overhead hidden without data
