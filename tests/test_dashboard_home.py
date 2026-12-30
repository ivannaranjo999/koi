"""T-478, T-564: the Pond and Summary answer "what do I need to do?": idea box, Needs you, Now, Next, Done today, new project."""

import datetime as dt
import json
import re

from koi import config as config_mod, paths
from koi.board import Board
from koi.web import api_home, assets
from webpage import page_source
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

HTML = page_source()
MARKUP = (assets.STATIC / "index.html").read_text()
CSS = assets.css_bundle().decode()
NEEDS = (assets.JS_DIR / "needs.js").read_text()


def test_home_has_the_idea_box_needs_you_now_next_and_done():
    main = MARKUP[MARKUP.index("<main"):MARKUP.index("</main>")]
    order = [main.index(f'id="{i}"') for i in ("ideaText", "needs", "sumUsage", "nowList", "nextList", "doneList", "releasedList")]
    assert order == sorted(order)
    assert 'aria-keyshortcuts="Control+Enter"' in main and "e.ctrlKey||e.metaKey" in HTML
    assert "/ideas`" in HTML and 'id="ideaPriority"' in main and 'id="ideaBug"' in main


def test_removed_parts_and_their_code_are_gone():
    for gone in ('id="agents"', 'id="decisions"', 'id="projects"', 'id="sweeps"', 'id="events"', 'id="addRepo"',
                 "digestCard", "renderAgents", "loadSweeps", "loadDecisions", "detectRepo", "pondFish"):
        assert gone not in HTML, gone


def test_needs_you_covers_every_source_and_is_hidden_when_empty():
    assert re.search(r'<section id="needs"[^>]*hidden', MARKUP)
    for i in ("gatesList", "holdsList", "deploysList", "needsList", "healthList"):
        assert f'id="{i}"' in MARKUP, i
    for part in ("loadGates", "/api/actions", "dataNeedRow", "actionRow", "p.health", '"Done"'):
        assert part in NEEDS, part
    holds = (assets.JS_DIR / "holds.js").read_text()
    assert 'send("retry", {note:' in holds  # a ticket held for another reason gets an answer field


def test_ids_stay_out_of_the_foreground():
    for name in ("needs.js", "home.js", "gates.js", "holds.js"):
        js = (assets.JS_DIR / name).read_text()
        assert not re.search(r'el\("a",\{[^}]*\}[^)]*\}, \w\.ticket\)', js), name
    assert "title:ticket" in NEEDS  # the id is a tooltip on the title


def test_one_status_message_and_the_lists_are_not_live():
    assert 'id="needsSay" class="sr" role="status"' in MARKUP
    assert "if (n !== showNeedsCount.n)" in NEEDS
    cols = MARKUP[MARKUP.index('id="homeCols"'):MARKUP.index('<section id="places"')]
    assert "aria-live" not in cols


def test_empty_states_and_new_project():
    for words in ("This project has nothing yet", "Nothing is running.", "Nothing is waiting to start.",
                  "Nothing finished yet today.", "koi is not running", "Lost the connection",
                  "What do you want to build?", "koi init", "koi create project --repo PATH"):
        assert words in HTML, words
    assert 'mode:"new"' in HTML and "proposeName" in HTML and "NEW_PROJECT" in HTML


def test_cards_share_the_row_and_wrap_without_script():
    for grid in (".needgrid",):
        assert re.search(re.escape(grid) + r"\{grid-template-columns:repeat\(auto-fit,minmax\(min\(\d+px,100%\),1fr\)\)", CSS)
    assert ".homecols{grid-template-columns:minmax(0,1fr)" in CSS
    assert "overflow-wrap:anywhere" in CSS


def test_done_today_has_the_first_picture_and_skips_older_work(web, tmp_path):
    cfg = config_mod.load("webby")
    board = Board.for_config(cfg)
    board.ensure()
    new = board.create("Shown", "## Goal\nx\n", status="done")
    old = board.create("Old", "## Goal\nx\n", status="done")
    path = old.path
    path.write_text(re.sub(r"updated: .*", f"updated: '{dt.date(2020, 1, 1)} 10:00'", path.read_text()))
    dest = paths.proofs_dir("webby") / new.id
    dest.mkdir(parents=True)
    (dest / "proof.json").write_text(json.dumps({"runs": [{"run": 3, "files": [
        {"name": "cli.txt", "kind": "text"}, {"name": "home.png", "kind": "image"}]}]}))
    done = api_home.done_today("webby", board.tickets())
    assert [d["title"] for d in done] == ["Shown"]
    assert dt.datetime.fromisoformat(done[0]["at"]).tzinfo  # the browser formats it
    assert done[0]["shot"] == f"/api/projects/webby/tickets/{new.id}/proof/r3-home.png"
    status, text = call(f"{web}/api/projects/webby")
    assert status == 200 and json.loads(text)["done_today"] == done


def test_hidden_local_ai_fields_do_not_block_creating_a_project():
    js = (assets.JS_DIR / "toolpick.js").read_text()
    assert "p.local.hidden = p.model.disabled = p.url.disabled = off" in js  # required + hidden would block submit
    assert js.count("syncToolPick(p);") >= 2  # also when the fields are first drawn, before koi offered tools


def test_an_answered_card_keeps_the_keyboard_in_place_and_a_question_is_named():
    core, needs = ((assets.JS_DIR / f).read_text() for f in ("core.js", "needs.js"))
    assert 'on.closest("#needs")' in core and "keepNeedsFocus(on)" in core
    assert '"#placeH" : "#needs-h"' in needs and 'id="needs-h" tabindex="-1"' in HTML
    assert 'h.answer ? "Question" : "Stuck"' in (assets.JS_DIR / "holds.js").read_text()
