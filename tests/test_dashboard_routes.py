"""T-482: addresses of the removed dashboard pages open Home or Board, and nothing of those pages is left."""
import json
import re
import shutil
import subprocess

import pytest

from koi.web import assets

JS = assets.js_bundle().decode()
SRC = assets.page_source() + assets.css_bundle().decode()
ROUTING = JS[JS.index("const PLACES = {"):JS.index("function go(place, tab)")]

# A page just big enough for applyRoute: every element is a stub, and history.replaceState is recorded.
DOM = """
const mk = () => ({dataset:{}, classList:{toggle(){}}, setAttribute(){}, removeAttribute(){}, focus(){}});
const els = {}, $ = s => els[s] || (els[s] = mk());
const document = {body:mk(), querySelector:$, querySelectorAll:()=>[]}, window = {scrollTo(){}};
const location = {hash:""}, replaced = [];
const history = {replaceState(_s, _t, h){ replaced.push(h); location.hash = h; }};
function setTitle(){}
"""

HOME = ["", "#", "#/", "#/home", "#/activity", "#/activity/runs", "#/activity/history", "#/activity/release", "#/insights",
        "#/insights/models", "#/settings", "#/settings/settings", "#/settings/workflow", "#/settings/mcp",
        "#/settings/maintenance", "#/settings/summary", "#/nothing", "#/home/x", "#/constructor", "#/__proto__/x"]
BOARD = {"#/board": "board", "#/board/board": "board", "#/board/deps": "deps", "#/board/queue": "queue",
         "#/board/runs": "board", "#/board/nothing": "board", "#/board/constructor": "board", "#/board/queue/x": "queue"}
FINE = {"", "#", "#/home", "#/board", "#/board/board", "#/board/deps", "#/board/queue"}


@pytest.fixture(scope="module")
def routes():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    script = DOM + ROUTING + f"""
const out = {{}};
for (const h of {json.dumps(HOME + list(BOARD))}){{
  location.hash = h; replaced.length = 0; applyRoute(true);
  const first = [...replaced], place = document.body.dataset.place;
  applyRoute(true);  // the new address is a good one: nothing to replace any more
  out[h] = {{place, title:$("#placeH").textContent, replaced:first, again:replaced.length-first.length, hash:location.hash,
    shown:["board","deps","queue"].filter(t=>$("#tab-"+t).hidden===false)}};
}}
console.log(JSON.stringify(out));"""
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


@pytest.mark.parametrize("address", HOME)
def test_old_and_unknown_addresses_open_home(routes, address):
    got = routes[address]
    assert (got["place"], got["title"], got["again"]) == ("home", "Home", 0)
    if address not in FINE and address != "#/":
        assert got["replaced"] == ["#/home"]  # replaced, so Back does not return to the old address


@pytest.mark.parametrize("address,tab", BOARD.items())
def test_board_addresses_open_the_board(routes, address, tab):
    got = routes[address]
    assert (got["place"], got["title"], got["shown"], got["again"]) == ("board", "Board", [tab], 0)
    assert got["replaced"] == ([] if address in FINE else ["#/board/queue" if tab == "queue" else "#/board"])


def test_routing_never_adds_a_history_entry_for_an_old_address():
    assert "location.hash =" not in ROUTING and "pushState" not in JS


def test_nothing_of_the_removed_pages_is_left():
    for name in ("oldpages.js", "settings.js", "workflow.js", "mcp.js"):
        assert not (assets.JS_DIR / name).exists() and name not in assets.JS_PARTS
    for word in ("loadSettings", "loadWorkflow", "loadMcp", "loadModels", "loadMaintenance", "renderHistory", "loadOverhead",
                 "openSettingsFor", "relDecision", "rowsTable", "oldnav", "wfstage", "mcpcard", ".setf", "tab-runs", "tab-summary"):
        assert word not in SRC, word


def test_no_request_to_an_endpoint_only_the_old_pages_used():
    for path in ("/api/mcp", "/api/skills", "/api/data?", "/settings`", "/workflow", "/roles", "/models", "/jobs", "/overhead",
                 "/history", "/commits", "/release"):
        assert path not in JS, path
    assert re.findall(r'"/api/settings"[^)]*', JS) == ['"/api/settings", {changes:{dashboard_lan:on}, reset:[]}']  # the Phone dialog


def test_unused_code_stays_out():
    """Every top-level name of the script is used somewhere, and every class or id in the stylesheet exists in the page."""
    page = assets.page_source() + (assets.STATIC / "pair.html").read_text()
    names = re.findall(r"^(?:async )?(?:function|const|let) ([\w$]+)", JS, re.M)
    assert [n for n in names if len(re.findall(rf"(?<![\w$]){re.escape(n)}(?![\w$])", page)) < 2] == []
    css = re.sub(r"/\*.*?\*/", "", assets.css_bundle().decode(), flags=re.S)
    selectors = " ".join(re.findall(r"([^{}]+)\{", css))
    words = set(re.findall(r"[\w-]+", page))
    built = {"merge-tests", "merge-landing", "merge-resolver", "xterm-rows", "xterm-viewport"}  # "merge-"+stage; xterm.js
    assert set(re.findall(r"[.#]([a-zA-Z][\w-]*)", selectors)) - words - built == set()


def test_speed_panel_gives_the_command_of_each_setting():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    fn = re.search(r"^function setCommand.*$", JS, re.M).group(0)
    script = 'const state = {selected:"demo"};' + fn + 'console.log(setCommand("billing.pace")); console.log(setCommand("max_parallel"));'
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert r.stdout.splitlines() == ["koi config set billing.pace VALUE --project demo", "koi config set max_parallel VALUE"]
    assert "applies a project's setting to new runs without a restart" in JS and "next time koi starts" not in JS  # docs/settings.md
