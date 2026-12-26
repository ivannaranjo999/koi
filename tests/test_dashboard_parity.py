"""T-561: no tag, usage line or action of the dashboard gets lost.

`fixtures/dashboard_inventory.json` is what the dashboard showed and did before its new look.
AN ENTRY MAY LEAVE THE FIXTURE, OR GET WEAKER, ONLY WHEN THE OWNER SAID SO. When a change breaks
this test, bring the tag or the action back. Adding entries is welcome.

The whole dashboard script runs in node on a small DOM made from index.html (`dashboard_dom.js`).
Tags are read from what is rendered. An action is one API call that some control of a view makes, or
one thing it changes on the page (`dashboard_scenes.js`): where a control sits does not matter.
"""
import json
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from koi.web import assets

HERE = Path(__file__).parent
INVENTORY = json.loads((HERE / "fixtures" / "dashboard_inventory.json").read_text())
VOID = {"meta", "link", "input", "br", "img", "hr"}


class Tree(HTMLParser):
    """index.html as nested {tag, attrs, kids}; the scripts are left out."""

    def __init__(self, text):
        super().__init__()
        self.open = [{"tag": "#root", "attrs": {}, "kids": []}]
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "kids": []}
        self.open[-1]["kids"].append(node)
        if tag not in VOID:
            self.open.append(node)

    def handle_startendtag(self, tag, attrs):
        self.open[-1]["kids"].append({"tag": tag, "attrs": dict(attrs), "kids": []})

    def handle_endtag(self, tag):
        for i in range(len(self.open) - 1, 0, -1):
            if self.open[i]["tag"] == tag:
                del self.open[i:]
                return

    def handle_data(self, data):
        if data.strip() and self.open[-1]["tag"] not in ("script", "style"):
            self.open[-1]["kids"].append(data)


@pytest.fixture(scope="module")
def dashboard(tmp_path_factory):
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    page = next(k for k in Tree((assets.STATIC / "index.html").read_text()).open[0]["kids"] if isinstance(k, dict) and k["tag"] == "html")
    script = tmp_path_factory.mktemp("parity") / "dashboard.js"
    script.write_text("\n".join([f"const PAGE = {json.dumps(page)};", (HERE / "dashboard_dom.js").read_text(),
                                 assets.js_bundle().decode(), (HERE / "dashboard_scenes.js").read_text()]))
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout, r.stderr[-1500:]
    return json.loads(r.stdout.splitlines()[-1])


def matches(want, got):
    for field, value in want.items():
        if field in ("name", "in"):
            continue
        if field == "starts":
            if not got["text"].startswith(value):
                return False
        elif field == "class":
            if not set(value.split()) <= set(got["class"].split()):
                return False
        elif got[field] != value:
            return False
    return True


@pytest.mark.parametrize("entry", INVENTORY["shown"], ids=lambda e: e["name"])
def test_still_shown(dashboard, entry):
    elements = dashboard["renderings"][entry["in"]]
    assert any(matches(entry, e) for e in elements), f"the dashboard lost: {entry['name']} (in {entry['in']}): {entry}"


@pytest.mark.parametrize("entry", INVENTORY["calls"], ids=lambda e: e["name"])
def test_action_still_calls_the_server(dashboard, entry):
    made = dashboard["calls"][entry["in"]]
    assert entry["call"] in made, f"the dashboard lost the action: {entry['name']} (in {entry['in']}); calls made: {made}"


@pytest.mark.parametrize("name", INVENTORY["page"])
def test_action_on_the_page_still_works(dashboard, name):
    assert dashboard["probes"].get(name) is True, f"the dashboard lost the action: {name}: {dashboard['probes'].get(name)}"
