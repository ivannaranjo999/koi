import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HTML = (Path(__file__).resolve().parents[1] / "src/koi/web/static/index.html").read_text()
START = HTML.index("function cleanTicketText")
BLOCK = HTML[START:HTML.index("function ticketSummary(", START)]
OPEN = HTML[HTML.index("async function openTicket"):HTML.index("async function renderHistory")]

TEXT = "---\nid: T-1\nbranch: null\npr: null\nreturn_to: ~\nlast_failure: ''\ndepends_on: []\nstatus: planned\nnote: 'a\n  null'\n---\n\n## Goal\nbranch: null stays in the body\n"


def test_openticket_uses_the_helpers_not_the_raw_text():
    assert "cleanTicketText(t.text)" in OPEN and "ticketSummary(t)" in OPEN
    assert 'el("pre",{}, t.text)' not in OPEN
    assert "Raw ticket" in OPEN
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
