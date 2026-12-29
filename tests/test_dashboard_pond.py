"""T-526: the Pond page (js/pond.js, css/pond.css) as the dashboard serves it."""
from webpage import page_source
from koi.web import assets, server

HTML = page_source()
JS = (assets.JS_DIR / "pond.js").read_text()
CSS = (assets.CSS_DIR / "pond.css").read_text()


def test_the_page_is_linked_and_served():
    assert 'href="#/pond" data-place="pond">Pond<' in HTML and 'id="pondSentence"' in HTML
    assert any(p.fullmatch("/api/pond") for p, _ in server.GETS)


def test_the_pond_has_no_list_and_no_cards():
    pond = HTML[HTML.index('<section id="pond"'):HTML.index('<div id="summary"')]
    assert pond.count("<ul") == 1 and 'id="pondTags"' in pond  # the labels of the fish
    assert "pondList" not in HTML and "pcard" not in assets.css_bundle().decode()


def test_it_asks_only_while_the_pond_or_summary_is_shown():
    assert 'if (document.body.dataset.place === "board") return;' in JS


def test_now_reuses_the_shared_views_and_keeps_focus():
    summary = (assets.JS_DIR / "summary.js").read_text()
    for call in ("openRun(", "runButtons(", "holdFocus("):
        assert call in JS + summary
    assert '"data-fk":"open "+key' in summary and "aria-label" in summary


def test_the_link_is_marked_as_current_in_the_phone_sheet_too():
    shell = (assets.JS_DIR / "shell.js").read_text()
    assert 'querySelectorAll("a[data-place]")' in shell  # the sheet is outside <header>
    assert 'id="barSheetBody" class="controls barsheetbody"' in HTML  # .controls gives the link its button look
