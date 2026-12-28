"""Dashboard shell (T-256, T-477): top bar, Pond, Summary and Board, hash routes."""
from koi.web import assets
from koi.web.assets import page_source
import re

from koi.web import server

HTML = page_source()
CSS = assets.css_bundle().decode()
PLACES = ["pond", "summary", "board"]


def _places_js():
    block = re.search(r"const PLACES = \{(.*?)\n\};", HTML, re.S).group(1)
    return {m.group(1): re.findall(r'"(\w+)"', m.group(2)) for m in re.finditer(r"(\w+):\{title:\"\w+\", head:\"[^\"]+\", tabs:\[([^\]]*)\]", block)}


def test_only_pond_summary_and_board_are_places():
    header = re.search(r"<header>.*?</header>", HTML, re.S).group(0)
    assert re.findall(r'href="#/(\w+)"', header) == ["pond", "pond", "summary", "board"]
    assert set(re.findall(r'href="#/([\w/]+)"', HTML)) == {"pond", "summary", "board", "board/queue"}
    assert "Old pages" not in HTML and "oldNav" not in HTML


def test_bar_has_every_control_and_works_without_ai():
    header = re.search(r"<header>.*?</header>", HTML, re.S).group(0)
    for i in ("projSel", "speedPill", "meters", "pauseBtn", "stopall", "phoneBtn", "boardBtn", "kaiBtn", "themeBtn"):
        assert f'id="{i}"' in header, i
    assert '${p.paused?"resume":"pause"}' in HTML and 'act("/api/stop")' in HTML
    assert 'if (confirm("Stop every running agent' in HTML  # stop asks first
    assert 'renderStatus(o)' in HTML and "koi is not running" in HTML


def test_every_tab_is_in_exactly_one_place():
    places = _places_js()
    assert list(places) == PLACES
    buttons = re.findall(r'<button[^>]*data-tab="(\w+)"', HTML)
    placed = [t for tabs in places.values() for t in tabs]
    assert sorted(placed) == sorted(buttons), "a tab was removed or duplicated"


def test_routing_and_a11y_hooks():
    assert 'addEventListener("hashchange"' in HTML
    assert "aria-current" in HTML and 'setAttribute("aria-current","page")' in HTML
    assert 'class="skip" id="skipLink" href="#main"' in HTML and 'id="main"' in HTML
    # the skip link must not change the hash (#main is not a route; it would jump to the Pond)
    i = HTML.index('$("#skipLink").addEventListener("click"')
    assert "preventDefault()" in HTML[i:i + 200] and ".focus()" in HTML[i:i + 200]
    assert 'id="placeH"' in HTML and "h.focus(" in HTML  # focus moves on route change
    assert 'id="projSel"' in HTML  # project selector lives in the shell header
    assert 'role="tablist"' in HTML and "aria-selected" in HTML


def test_js_ids_and_panels_still_exist():
    for i in ("needs", "ideaText", "nowList", "newProj", "stopall",
              "meters", "speedPill", "projPanel"):
        assert f'id="{i}"' in HTML, i
    assert re.findall(r'id="tab-(\w+)"', HTML) == ["board", "deps", "queue"]


def test_shell_css_layouts():
    assert "body:not([data-place=board]) #projPanel{display:none}" in CSS
    assert "env(safe-area-inset-bottom)" in CSS
    assert "max-width:1600px" not in CSS and "380px}" not in CSS  # pages use the whole width
    assert "@media (max-width:1100px){main{grid-template-columns:minmax(0,1fr)}}" in CSS
    assert "@media (max-width:640px)" in CSS
    assert "--tap:44px" in CSS and "min-height:var(--tap)" in CSS
    assert ".skip:focus" in CSS
    # a closed drawer is not focusable and casts no shadow
    assert "visibility:hidden" in CSS and ".drawer.open{transform:none;visibility:visible}" in CSS


def test_project_meta_wraps_on_phone():
    # `.row>.fit` never shrinks; on a 390px screen the project line must wrap, not run past the card.
    phone = CSS[CSS.index("@media (max-width: 700px)"):]
    assert ".row>#projMeta{flex:1 1 100%;min-width:0" in phone
