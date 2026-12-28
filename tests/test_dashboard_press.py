"""T-589: the press effect stays inside the pressed element, and nothing moves."""

import re
import shutil

import pytest

from koi.web import assets

CSS = re.sub(r"/\*.*?\*/", "", assets.css_bundle().decode(), flags=re.S)
# properties that only paint inside the border box (box-shadow only when every shadow is inset)
INSIDE = {"color", "background-color", "background-image", "border-color"}


def active_rules():
    return [(sel.strip(), body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS) if ":active" in sel]


def draws_outside(body: str) -> list[str]:
    bad = []
    for decl in filter(None, (d.strip() for d in body.split(";"))):
        prop, value = (x.strip() for x in decl.split(":", 1))
        shadows = re.split(r",(?![^()]*\))", value)
        if prop == "box-shadow" and all(s.strip().startswith("inset") for s in shadows):
            continue
        if prop not in INSIDE:
            bad.append(decl)
    return bad


def test_the_check_refuses_a_ring():
    assert draws_outside("box-shadow:0 0 0 7px var(--ripple)")
    assert draws_outside("transform:scale(.97)") and draws_outside("outline:2px solid red")
    assert not draws_outside("box-shadow:inset 0 0 0 9px red;color:var(--text)")


def test_no_active_rule_draws_outside_the_element():
    rules = active_rules()
    assert rules
    assert [(sel, bad) for sel, body in rules if (bad := draws_outside(body))] == []


@pytest.fixture(scope="module")
def chromium():
    exe = shutil.which("chromium")
    if not exe:
        pytest.skip("chromium not installed")
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        yield browser
        browser.close()


PAGE = (f"<!doctype html><style>{assets.css_bundle().decode()}</style>"
        '<div class="tabs"><button class="on">Board</button><button>Queue</button></div>'
        '<p><button id="plain">Pause</button> <button class="primary">Send</button> <a class="btn" href="#">Pond</a></p>'
        '<div class="tk" tabindex="0">card</div><div class="pcard"><button class="ptitle">agent</button></div>')

LOOK = """e => { const s = getComputedStyle(e), r = e.getBoundingClientRect();
  return {shadow: s.boxShadow, image: s.backgroundImage, color: s.color, box: [r.x, r.y, r.width, r.height]}; }"""


@pytest.mark.parametrize("selector,tinted", [
    (".tabs button.on", False), (".tabs button:not(.on)", False),
    ("#plain", True), (".primary", True), ("a.btn", True), (".tk", True),
])
def test_a_held_button(chromium, selector, tinted):
    page = chromium.new_page()
    try:
        page.set_content(PAGE)
        el = page.locator(selector).first
        el.hover()
        before = el.evaluate(LOOK)
        page.mouse.down()
        held = el.evaluate(LOOK)
        assert held["box"] == before["box"] and held["shadow"] == "none"
        assert ("linear-gradient" in held["image"]) is tinted
        if not tinted:
            assert held["color"] != before["color"]
    finally:
        page.close()


def test_a_pond_card_is_tinted_through_its_title(chromium):
    page = chromium.new_page()
    try:
        page.set_content(PAGE)
        card = page.locator(".pcard")
        before = card.evaluate(LOOK)["image"]
        page.locator(".ptitle").hover()
        page.mouse.down()
        assert card.evaluate(LOOK)["image"] != before and page.locator(".ptitle").evaluate(LOOK)["image"] == "none"
    finally:
        page.close()


def test_the_focus_ring_of_a_tab_is_inside_its_scrolling_row(chromium):
    page = chromium.new_page()
    try:
        page.set_content(PAGE)
        page.keyboard.press("Tab")
        ring = page.evaluate("(s => [s.outlineStyle, parseFloat(s.outlineOffset) + parseFloat(s.outlineWidth)])"
                             "(getComputedStyle(document.activeElement))")
        assert ring[0] == "solid" and ring[1] <= 0
    finally:
        page.close()
