"""T-482: addresses of the removed dashboard pages open the Pond or the Board, and nothing of those pages is left."""
import json
import re
import shutil
import subprocess

import pytest

from webpage import page_source
from koi import machine_billing
from koi.web import assets

JS = assets.js_bundle().decode()
SRC = page_source() + assets.css_bundle().decode()
ROUTING = JS[JS.index("const PLACES = {"):JS.index("function go(place, tab)")]

# A page just big enough for applyRoute: every element is a stub, and history.replaceState is recorded.
DOM = """
const mk = () => ({dataset:{}, classList:{toggle(){}}, setAttribute(){}, removeAttribute(){}, focus(){}});
const els = {}, $ = s => els[s] || (els[s] = mk());
const document = {body:mk(), querySelector:$, querySelectorAll:()=>[]}, window = {scrollTo(){}};
const location = {hash:""}, replaced = [];
const history = {replaceState(_s, _t, h){ replaced.push(h); location.hash = h; }};
function setTitle(){}
function loadPond(){}
"""

OLD = ["", "#", "#/", "#/home", "#/activity", "#/activity/runs", "#/activity/history", "#/activity/release", "#/insights",
        "#/insights/models", "#/settings", "#/settings/settings", "#/settings/workflow", "#/settings/mcp",
        "#/settings/maintenance", "#/settings/summary", "#/nothing", "#/home/x", "#/pond/x", "#/summary/x", "#/constructor", "#/__proto__/x"]
PLACED = {"#/pond": ("pond", "Pond"), "#/summary": ("summary", "Today so far")}
BOARD = {"#/board": "board", "#/board/board": "board", "#/board/deps": "deps", "#/board/queue": "queue",
         "#/board/runs": "board", "#/board/nothing": "board", "#/board/constructor": "board", "#/board/queue/x": "queue"}
FINE = {"#/pond", "#/summary", "#/board", "#/board/board", "#/board/deps", "#/board/queue"}


@pytest.fixture(scope="module")
def routes():
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    script = DOM + ROUTING + f"""
const out = {{}};
for (const h of {json.dumps(OLD + list(PLACED) + list(BOARD))}){{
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


@pytest.mark.parametrize("address", OLD)
def test_old_and_unknown_addresses_open_a_real_place(routes, address):
    got = routes[address]
    place = "summary" if address.startswith("#/summary") else "pond"
    assert (got["place"], got["again"]) == (place, 0)
    assert got["replaced"] == [f"#/{place}"]  # replaced, so Back does not return to the old address


@pytest.mark.parametrize("address,want", PLACED.items())
def test_the_places_open_under_their_address(routes, address, want):
    got = routes[address]
    assert ((got["place"], got["title"]), got["replaced"]) == (want, [])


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


def test_unused_code_stays_out():
    """Every top-level name of the script is used somewhere, and every class or id in the stylesheet exists in the page."""
    page = page_source() + (assets.STATIC / "pair.html").read_text()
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
    keys = ["billing.max_parallel", "max_parallel", *machine_billing.KEYS]  # those have no project level
    script = 'const state = {selected:"demo"};' + fn + "".join(f'console.log(setCommand("{k}", {json.dumps(list(machine_billing.KEYS))}));' for k in keys)
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert r.stdout.splitlines() == ["koi set config billing.max_parallel VALUE --project demo", "koi set config max_parallel VALUE",
                                     *[f"koi set config {k} VALUE" for k in machine_billing.KEYS]]
    assert "applies a project's setting to new runs without a restart" in JS and "next time koi starts" not in JS  # docs/settings.md
