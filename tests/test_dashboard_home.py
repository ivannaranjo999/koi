"""T-257: Home overview (status, agents in the pond, needs you, secondary cards) is plain markup + CSS."""

from koi.web import assets
from koi.web.assets import page_source
import re

from koi.web import server

HTML = page_source()
CSS = assets.css_bundle().decode()


def test_home_keeps_every_panel():
    for i in ("homeStatus", "homeState", "homeNext", "homeRel", "gateLine", "needs", "needsList", "agents", "pond",
              "sweeps", "decisions", "ideaText", "ideaSend", "events", "addRepo", "addBtn", "projects"):
        assert f'id="{i}"' in HTML, i


def test_status_and_pond_come_first_and_secondary_cards_are_in_the_aside():
    main = HTML[HTML.index("<main"):HTML.index("</main>")]
    section, aside = main.split("<aside", 1)
    assert section.index('id="homeStatus"') < section.index('id="needs"') < section.index('id="pond"')
    for i in ("ideaText", "sweeps", "events", "addRepo"):
        assert f'id="{i}"' in aside, i


def test_pond_fish_are_css_only_transform_motion_and_still_when_reduced():
    assert "@keyframes koi-swim{" in CSS
    body = re.search(r"@keyframes koi-swim\{(.*?)\}\s*(?=@)", CSS, re.S).group(1)
    assert set(re.findall(r"([a-z-]+):", body)) - {"transform"} == set()
    m = re.search(r"@media \(prefers-reduced-motion:no-preference\)\{(.*?)@supports", CSS, re.S)
    assert ".pondfish{animation:koi-swim" in m.group(1)
    assert re.search(r"@media \(prefers-reduced-motion:reduce\)\{\.pondfish,\.pulse\{animation:none!important", CSS)


def test_status_words_and_empty_states():
    for words in ("koi is not running", "Paused by you", "Idle: no more work", "Nothing is ready to start",
                  "No release yet", "Nothing needs you", "The pond is calm"):
        assert words in HTML, words


def test_home_cards_reveal_in_css_only():
    assert HTML.count("reveal") >= 3
    assert "IntersectionObserver" not in HTML


def test_last_release_append_spreads_its_kids():
    assert "rl.append(r.last_tag, ...(" in HTML
    assert "rl.append(r.last_tag, r.last_date ? [" not in HTML
