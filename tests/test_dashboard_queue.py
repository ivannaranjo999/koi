"""Queue tab and the Home "Now + next 3" card (T-332): static checks of the page, JS and CSS."""

from koi.web import assets
from koi.web.assets import page_source
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "src" / "koi" / "web" / "static"
HTML = page_source()
CSS = assets.css_bundle().decode()


def _queue_js() -> str:
    a = HTML.index("// Queue (T-332)")
    return HTML[a:HTML.index("async function renderProject")]


def test_queue_tab_sits_after_dependencies_in_board_place():
    assert HTML.index('data-tab="deps"') < HTML.index('data-tab="queue"') < HTML.index('data-tab="runs"')
    assert 'id="tab-queue"' in HTML
    assert 'tabs:["board","deps","queue"]' in HTML
    assert re.search(r'ALL_TABS = \["board","deps","queue"', HTML)
    assert "#tab-queue" in CSS


def test_queue_loads_on_refresh_from_api():
    assert "/api/queue?project=" in _queue_js()
    assert "await loadQueue();" in HTML


def test_queue_three_parts_and_detail():
    js = _queue_js()
    for word in ("qnow", "qstrip", "Running now", "Next up", "Waiting", '"details"',
                 "Lost to", "Q_RULE", "Starts when", "no AI"):
        assert word in js, word
    assert "bug fixes first, then priority" in js


def test_unknown_code_falls_back_to_generic_icon_and_text():
    js = _queue_js()
    assert 'k ? k[0] : ((r && r.icon) || "•")' in js  # unknown code: server icon or a generic bullet
    assert "first.text ? `${g.code}: ${first.text}`" in js  # and the reason's own text
    assert "case " not in js  # no per-code special cases


def test_queue_never_uses_innerhtml_and_missing_snapshot_is_calm():
    js = _queue_js()
    assert "innerHTML" not in js
    assert "No queue yet" in js
    assert 'id="nextList"' in HTML and "slice(0,3)" in HTML


def test_queue_css_uses_tokens_and_no_motion():
    a = CSS.index("/* queue tab and Home card (T-332)")
    end = CSS.find("\n/* ", a + 1)  # only this section: later ones may animate
    block = CSS[a:end if end > 0 else len(CSS)]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block)
    assert "animation" not in block and "transition" not in block
    assert "flex-wrap:wrap" in block  # the pipeline strip wraps; only the board scrolls sideways (T-481)


def test_queue_keeps_open_rows_on_rerender():
    js = _queue_js()
    assert '"data-id":e.id' in js
    assert 'details.qrow[open]' in js and "d.open = true" in js


def test_merge_queue_section_after_running_and_optional():
    js = _queue_js()
    assert js.index('"Running now"') < js.index('"Merge queue"') < js.index('"Next up"')
    assert "Array.isArray(snap.merge_queue)" in js  # a snapshot of an older koi shows no section
    assert "check_waiting:" in js and '"merge:"+e.id' in js  # own row key: the ticket is also in another section
    assert "qWaits(by.filter" in js  # the collapsed row names what it waits for, as the CLI does
