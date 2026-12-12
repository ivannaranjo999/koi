"""T-221: why koi runs fewer agents: /api/overview gate_line, `koi status` line, hidden at full capacity."""

import datetime as dt
import json

from koi import ops
from koi.web import server
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

LIMITED = {"kind": "slow_band", "allowed": 1, "max": 3, "reason": "tech reason", "setting": "billing.slow_band",
           "message": "Slowed to 1 of 3 agents: usage is close to your limit", "resume_at": None}


def write_state(gate_info, running=True, key=True):
    data = {"supervisor": {"running": running, "updated": dt.datetime.now(dt.timezone.utc).isoformat()},
            "projects": {}}
    if key:
        data["gate_info"] = gate_info
    server.state_path().parent.mkdir(parents=True, exist_ok=True)
    server.state_path().write_text(json.dumps(data))


def overview(web):
    status, text = call(web + "/api/overview")
    assert status == 200, text
    return json.loads(text)


def test_overview_exposes_gate_line_when_limited(web):
    write_state(LIMITED)
    o = overview(web)
    assert o["gate_info"]["allowed"] == 1 and o["gate_info"]["max"] == 3
    assert o["gate_line"] == "Slowed to 1 of 3 agents: usage is close to your limit (your setting: billing.slow_band)"


def test_overview_hidden_at_full_capacity_and_old_state(web):
    write_state({**LIMITED, "kind": "full", "allowed": 3})
    assert overview(web)["gate_line"] == "" and overview(web)["gate_info"] is None
    write_state(None, key=False)  # old state.json without gate_info
    assert overview(web)["gate_info"] is None
    write_state(LIMITED, running=False)
    assert overview(web)["gate_line"] == ""


def test_gate_line_resume_time():
    resume = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()
    assert "back to full about" in ops.gate_line({**LIMITED, "resume_at": resume})
    assert "back to full" not in ops.gate_line({**LIMITED, "resume_at": resume}, with_resume=False)
    assert ops.gate_line(None) == "" and ops.gate_line({"allowed": 3, "max": 3, "message": "x"}) == ""


def test_html_has_gate_line_and_settings_link(web):
    html = (server.STATIC / "index.html").read_text()
    assert 'id="gateLine"' in html and "openSettingsFor" in html
