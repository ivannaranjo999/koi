"""Dashboard shell (T-256): five places, hash routes, every old tab reachable."""
from koi.web import assets
from koi.web.assets import page_source
import re

from koi.web import server

HTML = page_source()
CSS = assets.css_bundle().decode()
PLACES = ["home", "board", "activity", "insights", "settings"]


def _places_js():
    block = re.search(r"const PLACES = \{(.*?)\n\};", HTML, re.S).group(1)
    return {m.group(1): re.findall(r'"(\w+)"', m.group(2)) for m in re.finditer(r"(\w+):\{title:\"\w+\", tabs:\[([^\]]*)\]", block)}


def test_five_places_in_nav_with_hash_links():
    nav = re.search(r'<nav class="shell".*?</nav>', HTML, re.S).group(0)
    assert 'aria-label="Places"' in nav
    assert re.findall(r'href="#/(\w+)"', nav) == PLACES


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
    # the skip link must not change the hash (#main is not a route; it would jump to Home)
    i = HTML.index('$("#skipLink").addEventListener("click"')
    assert "preventDefault()" in HTML[i:i + 200] and ".focus()" in HTML[i:i + 200]
    assert 'id="placeH"' in HTML and "h.focus(" in HTML  # focus moves on route change
    assert 'id="projSel"' in HTML  # project selector lives in the shell header
    assert 'role="tablist"' in HTML and "aria-selected" in HTML


def test_js_ids_and_panels_still_exist():
    for i in ("needs", "sweeps", "decisions", "ideaText", "projects", "agents", "events", "stopall",
              "meters", "sup", "projPanel", "overheadPanel", "runsTable"):
        assert f'id="{i}"' in HTML, i
    for t in ("board", "deps", "runs", "models", "maintenance", "release", "history", "summary", "settings", "workflow", "mcp"):
        assert f'id="tab-{t}"' in HTML


def test_shell_css_layouts():
    assert "body:not([data-place=home]) .home-only{display:none}" in CSS
    assert "env(safe-area-inset-bottom)" in CSS
    assert "@media (min-width:1100px)" in CSS and "@media (min-width:701px)" in CSS
    assert "--tap:44px" in CSS and "min-height:var(--tap)" in CSS
    assert ".skip:focus" in CSS
    # a closed drawer is not focusable and casts no shadow
    assert "visibility:hidden" in CSS and ".drawer.open{transform:none;visibility:visible}" in CSS


def test_project_meta_wraps_on_phone():
    # `.row>.fit` never shrinks; on a 390px screen the project line must wrap, not run past the card.
    phone = CSS[CSS.index("@media (max-width: 700px)"):]
    assert ".row>#projMeta{flex:1 1 100%;min-width:0" in phone
