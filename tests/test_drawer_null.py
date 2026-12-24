import json
from koi.web.assets import page_source
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HTML = page_source()
START = HTML.index("function cleanTicketText")
BLOCK = HTML[START:HTML.index("function ticketSummary(", START)]
OPEN = HTML[HTML.index("// ---- Ticket view"):HTML.index("// ---- Old pages")]

TEXT = "---\nid: T-1\nbranch: null\npr: null\nreturn_to: ~\nlast_failure: ''\ndepends_on: []\nstatus: planned\nnote: 'a\n  null'\n---\n\n## Goal\nbranch: null stays in the body\n"


def test_openticket_uses_the_helpers_not_the_raw_text():
    assert "cleanTicketText(front)" in OPEN and "ticketSummaryItems(t)" in OPEN
    assert 'el("pre",{}, t.text)' not in OPEN
    assert '"Details"' in OPEN  # raw front matter lives in the Details fold (T-286)
    assert "${d.choice}" not in HTML


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_helpers_never_produce_null():
    t = {"id": "T-1", "status": "planned", "priority": 2, "kind": "bug", "branch": None, "pr": None,
         "parent": None, "depends_on": [], "blocked": None, "run": None}
    script = BLOCK + f"""
console.log(JSON.stringify({{text: cleanTicketText({json.dumps(TEXT)}), items: ticketSummaryItems({json.dumps(t)})}}));
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-500:]
    got = json.loads(out.stdout)
    head, body = got["text"].split("\n---\n", 1)
    assert not re.search(r"^\w+:\s*(null|~|''|\[\])\s*$", head, re.M)
    assert "status: planned" in head and "note: 'a\n  null'" in head
    assert "branch: null stays in the body" in body
    assert [i[0] for i in got["items"]] == ["Status", "Priority", "Kind"]
    assert "null" not in json.dumps(got["items"]) and "undefined" not in json.dumps(got["items"])


def _call_args(src, start):
    """Text of the balanced (...) argument list opening at src[start], with string literals blanked."""
    depth, i, out, quote = 0, start, [], None
    while i < len(src):
        c = src[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'`":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return "".join(out)
        out.append(c)
        i += 1
    raise AssertionError("unbalanced call")


def test_no_replacechildren_call_can_receive_null():
    # replaceChildren(null) renders the text "null"; nullable children go through fill() or el().
    bad = []
    for m in re.finditer(r"\.replaceChildren\(", HTML):
        args = _call_args(HTML, m.end() - 1)
        # nested el(...)/fill(...) calls drop nulls themselves; only top-level nulls matter
        top, depth = [], 0
        for c in args:
            depth += c == "("
            if depth <= 1:
                top.append(c)
            depth -= c == ")"
        if re.search(r"\bnull\b", "".join(top)):
            bad.append(HTML.count("\n", 0, m.start()) + 1)
    assert not bad, f"replaceChildren with a possible null child at app.js bundle lines {bad}"


def test_drawer_and_release_tab_use_fill():
    assert 'fill($("#dBody"),' in OPEN and '$("#dBody").replaceChildren(' not in OPEN
    assert 'fill($("#tab-release"),' in HTML


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_fill_drops_null_children():
    start = HTML.index("function fill(")
    fn = HTML[start:HTML.index("\n", start)]
    script = fn + """
const node = {replaceChildren(...k){ this.kids = k; }};
fill(node, "a", null, undefined, false, ["b", null], 0);
console.log(JSON.stringify(node.kids));
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-500:]
    assert json.loads(out.stdout) == ["a", "b", 0]


def test_opening_sheet_can_take_focus_at_once():
    # a visibility transition keeps the sheet hidden in the first frame, so Close could not be focused (T-480)
    from koi.web.assets import css_bundle

    css = css_bundle().decode()
    assert css.rindex(".drawer.open{transition:transform .2s}") > css.index("transition:transform .2s,visibility .2s")
