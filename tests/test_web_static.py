"""Static checks of the dashboard page (no browser): tab panes really hide."""

import re

from koi.web import server

HTML = (server.STATIC / "index.html").read_text()


def test_hidden_attribute_always_hides_even_with_author_display_rules():
    # `.board{display:grid}` would otherwise beat the `hidden` attribute, so Runs and
    # Project summary rendered under the kanban board (T-048).
    css = (server.STATIC / "koi.css").read_text()
    assert "[hidden]{display:none!important}" in css


def test_every_tab_button_has_a_pane_that_the_switcher_hides():
    buttons = re.findall(r'<button[^>]*data-tab="(\w+)"', HTML)
    assert buttons, "tab buttons not found"
    # the switcher sets `hidden` on every pane whose name it lists; the board pane is one of them
    assert re.search(r'for \(const t of ALL_TABS\) \$\("#tab-"\+t\)\.hidden', HTML), "tab switcher loop not found"
    arr = re.search(r'const ALL_TABS = \[([^\]]*)\]', HTML)
    assert arr, "ALL_TABS not found"
    listed = re.findall(r'"(\w+)"', arr.group(1))
    assert sorted(listed) == sorted(buttons)
    for name in buttons:
        assert f'id="tab-{name}"' in HTML, f"no pane for tab {name}"
    for name in ("board", "runs", "summary"):
        assert name in listed


def test_switcher_hides_the_board_pane_when_another_tab_is_chosen():
    # the pane hidden for non-board tabs is the same element that holds the kanban
    assert 'id="tab-board" class="board"' in HTML
    assert '$("#tab-"+t).hidden = (t!==tab)' in HTML


def test_release_tab_shows_the_last_release_decision():
    assert "relDecision" in HTML and "rl.decision.reason" in HTML


def test_custom_stage_gets_own_column_and_count(cfg):
    from koi.board import Board
    from koi.web import server
    from koi.workflow import Stage

    cfg.workflow.stages.insert(1, Stage(id="design", title="Design", kind="agent", roles=["planner"], on_pass="planned"))
    board = Board.for_config(cfg)
    board.ensure()
    t = board.create("x", "## Goal\nx\n", status="backlog")
    board.update(t.id, status="design")
    cols = [c["id"] for c in server.board_columns(cfg)]
    assert cols[:3] == ["backlog", "design", "planned"] and cols[-3:] == ["needs_human", "paused", "done"]
    assert server.project_summary(cfg, {})["counts"]["design"] == 1


def test_no_pick_up_wording_on_the_served_page():
    # T-111: the pipeline's build-start stage is called Ready / Building, never "Pick up"
    assert "pick up" not in HTML.lower()


def test_fallback_board_labels_match_the_one_name_set():
    # COLS is only the fallback when the API sends no columns; it must show the same names as workflow.LANES
    from koi import workflow as workflow_mod

    body = re.search(r"const COLS = (\[.*?\]);", HTML).group(1)
    cols = dict(re.findall(r'\["(\w+)","([^"]+)"\]', body))
    assert cols == {k: v[0] for k, v in workflow_mod.LANES.items()}


def test_workflow_page_has_legend_side_lanes_and_released_step():
    for text in ("wflegend", "Side lanes", "Released step", "set by git.auto_merge in Settings",
                 "wfkindhint", "kind===\"agent\"", "isEnd"):
        assert text in HTML, text


# ---- Phone access, pairing page and phone layout (T-163) ----

PAIR = (server.STATIC / "pair.html").read_text()
QR_JS = (server.STATIC / "qr.js").read_text()


def test_header_badge_and_turn_off_link_come_from_api_lan():
    assert 'id="lan" class="pill lanbadge" hidden' in HTML
    assert 'api("/api/lan")' in HTML and "LAN: " in HTML
    # the turn-off link only on the local page, and it writes dashboard_lan through the settings API
    assert "LOCAL_PAGE ? el(\"button\"" in HTML and "turn off" in HTML
    assert 'changes:{dashboard_lan:on}' in HTML and 'api("/api/settings"' in HTML


def test_phone_access_card_pairs_shows_qr_countdown_and_device_table():
    assert 'id:"phoneCard"' in HTML and "Phone access" in HTML  # built by JS, see phoneCard()
    assert "phoneToggle" in HTML and "setLan(e.target.checked)" in HTML
    assert 'api("/api/devices/pair-code"' in HTML and "Pair a phone" in HTML
    assert "KoiQR.encode(" in HTML and '<script src="/qr.js"></script>' in HTML
    assert "timerText()" in HTML and "Expires in" in HTML
    assert "relEl(isoOf(d.last_seen))" in HTML and "Revoke all" in HTML
    assert 'api("/api/devices")' in HTML and "/revoke-all" in HTML
    # the card is for the local page only; a phone never sees device management
    assert 'LOCAL_PAGE ? [phoneCard(), bar] : [bar]' in HTML


def test_pair_page_is_mobile_and_talks_to_the_pairing_api():
    assert 'name="viewport"' in PAIR and "width=device-width" in PAIR
    assert 'fetch("/api/pair"' in PAIR and 'location.replace("/")' in PAIR
    assert "Too many tries" in PAIR and "That code did not work" in PAIR
    assert 'autocomplete="one-time-code"' in PAIR and 'inputmode="text"' in PAIR
    assert "min-height:var(--tap)" in PAIR and "--tap:44px" in (server.STATIC / "koi.css").read_text()


def test_pair_page_main_resets_the_dashboard_two_column_grid():
    # koi.css gives the dashboard <main> a 2-column grid above 1100px; the pair page must
    # reset it, or its 420px card splits into a ~0px column and a 380px one on laptops.
    rule = re.search(r"\nmain\{([^}]*)\}", PAIR).group(1)
    assert "grid-template-columns:minmax(0,1fr)" in rule
    assert "padding:0" in rule and "margin:0" in rule


def test_phone_media_query_widens_targets_and_scrolls_the_board():
    css = (server.STATIC / "koi.css").read_text()
    start = css.index("@media (max-width: 700px){")
    block = css[start:css.index("\n}\n", start)]
    assert "min-height:44px" in block
    assert "scroll-snap-type:x mandatory" in block and "scroll-snap-align:start" in block
    assert ".drawer{width:100%" in block and "header{" in block
    assert ".tabs{flex-wrap:wrap}" in block


def test_no_external_requests_from_the_dashboard_or_pair_page():
    import re
    for text in (HTML, PAIR, QR_JS, (server.STATIC / "koi.css").read_text()):
        assert re.findall(r"https?://", text) == []
        assert re.findall(r"""(?:src|href)\s*=\s*["']//""", text) == []
        assert "@import" not in text and "fetch(\"http" not in text


def test_mcp_tab_and_page_exist():
    # T-195: nav entry next to Workflow/Settings, pane, loader, API calls and the approval confirm
    assert 'data-tab="mcp"' in HTML and 'id="tab-mcp"' in HTML
    assert "loadMcp" in HTML and 'if (state.tab==="mcp") loadMcp()' in HTML
    for call in ('"/api/mcp"+mcpQ()', '"/api/mcp/assign"', '"DELETE"', '"PUT"'):
        assert call in HTML, call
    assert "/${e.target.checked?\"enable\":\"disable\"}" in HTML
    assert "writes outside repo" in HTML and "body.approve = true" in HTML and "confirm(" in HTML[HTML.index("function mcpStage"):]


def test_mcp_secret_inputs_are_write_only():
    js = HTML[HTML.index("// ---- MCP tab"):HTML.index("async function refresh(){")]
    assert 'type:"password"' in js and "autocomplete:\"new-password\"" in js
    # the password input is never given a value from the server
    row = js[js.index("function mcpSecRow"):js.index("function mcpForm")]
    assert 'class:"sv"' in row and "value:val" not in row and ".value=" not in row.replace('.value="', "")
    assert "set: leave blank to keep" in row


def test_mcp_phone_layout_uses_shared_rules():
    assert "#tab-mcp{" in (server.STATIC / "koi.css").read_text() and "min-height:44px" in (server.STATIC / "koi.css").read_text()
