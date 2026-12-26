"""T-526: the Pond page (js/pond.js, css/pond.css) as the dashboard serves it."""
from koi.web import assets, server

HTML = assets.page_source()
JS = (assets.JS_DIR / "pond.js").read_text()
CSS = (assets.CSS_DIR / "pond.css").read_text()


def test_the_page_is_linked_and_served():
    assert 'id="pondBtn" href="#/pond"' in HTML and 'id="pondList"' in HTML and 'id="pondEmpty"' in HTML
    assert 'href="#/pond">See all agents' in HTML  # from the Now card of Home
    assert any(p.fullmatch("/api/pond") for p, _ in server.GETS)


def test_it_asks_only_while_shown():
    assert 'if (document.body.dataset.place !== "pond") return;' in JS


def test_cards_reuse_the_shared_views_and_keep_focus():
    for call in ("openRun(", "runButtons(", "holdFocus("):
        assert call in JS
    assert '"data-fk":"open "+key' in JS and "aria-label" in JS


def test_the_fish_is_decoration_and_still_without_motion():
    assert JS.count('aria-hidden="true"') >= 1
    assert CSS.index("prefers-reduced-motion:no-preference") < CSS.index("animation:koi-swim 5s")


def test_the_link_is_marked_as_current_in_the_phone_sheet_too():
    shell = (assets.JS_DIR / "shell.js").read_text()
    assert 'querySelectorAll("a[data-place]")' in shell  # the sheet is outside <header>
    assert 'id="barSheetBody" class="controls barsheetbody"' in HTML  # .controls gives the link its button look
