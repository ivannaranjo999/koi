"""T-221: why koi runs fewer agents: /api/overview gate_line, `koi status` line, hidden at full capacity."""

from koi.web import assets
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
    assert o["gate_line"] == "Slowed to 1 of 3 agents: usage is close to your limit"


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


def _g(allowed, **kw):
    return {"kind": "session_pace", "allowed": allowed, "max": 3, "message": "Paused: old", "numbers": "session 52% used, 41% of the window passed", **kw}


def test_gate_text_cases():
    n = "session 52% used, 41% of the window passed"
    assert ops.gate_text(_g(2), running=2) == f"Slowed to 2 of 3 agents: {n}"
    assert ops.gate_text(_g(1), running=0) == f"Slowed to 1 of 3 agents: {n}"
    assert ops.gate_text(_g(1), running=2) == f"Slowing down: 2 agents running, no new agent starts until 1 finishes (limit now 1 of 3: {n})"
    assert ops.gate_text(_g(1), running=3) == f"Slowing down: 3 agents running, no new agent starts until 2 finish (limit now 1 of 3: {n})"
    assert ops.gate_text(_g(0), running=2) == "Pausing: the 2 running agents finish, then koi waits"
    assert ops.gate_text(_g(0), running=1) == "Pausing: the 1 running agent finishes, then koi waits"
    assert ops.gate_text(_g(0), running=0) == "Paused: old"


def test_gate_text_resume_and_old_state():
    resume = "2026-12-16T20:00:00+00:00"
    assert ops.gate_text(_g(0, resume_at=resume), running=2).startswith("Pausing: the 2 running agents finish, then koi waits until ")
    assert "back to full about" in ops.gate_text(_g(2, resume_at=resume), running=1)
    old = {"kind": "slow_band", "allowed": 1, "max": 3, "message": "Slowed to 1 of 3 agents: x"}
    assert ops.gate_text(old) == "Slowed to 1 of 3 agents: x"
    assert ops.gate_text(old, running=2) == "Slowed to 1 of 3 agents: x"  # no numbers: old message
    assert ops.gate_text({**_g(1), "running": 2}).startswith("Slowing down: 2 agents running")


def test_pausing_keeps_until_without_resume_flag():
    resume = "2026-12-16T20:00:00+00:00"
    t = ops.gate_text(_g(0, resume_at=resume), running=1, with_resume=False, with_setting=False)
    assert t.startswith("Pausing: the 1 running agent finishes, then koi waits until ")
    assert "back to full" not in t
    assert "back to full" not in ops.gate_text(_g(2, resume_at=resume), running=1, with_resume=False)


def test_gate_info_of():
    from koi.budget import Gate
    resume = dt.datetime(2026, 12, 16, 20, 0, tzinfo=dt.timezone.utc)
    gi = ops.gate_info_of(Gate(1, "why", resume, "session_pace", "Slowed to 1 of 3 agents: x", "billing.pace",
                               "session 52% used"), 3, 2)
    assert gi == {"kind": "session_pace", "allowed": 1, "max": 3, "message": "Slowed to 1 of 3 agents: x",
                  "reason": "why", "numbers": "session 52% used", "resume_at": resume.isoformat(),
                  "setting": "billing.pace", "running": 2, "cause": "session_pace", "windows": [], "also": ""}
    assert ops.gate_info_of(Gate(5, "ok"), 3, 0)["kind"] == "full"
    assert ops.gate_text(gi).startswith("Slowing down: 2 agents running")


def test_status_text_prefers_supervisor_running_total(cfg):
    from koi.board import Board
    from koi.store import Store
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    store.add_run("T-001", "programmer", "sonnet")  # 1 run in this project, 3 across projects
    text = ops.status_text(cfg, store, board, running=True, gate_info={**_g(1), "running": 3})
    assert "Slowing down: 3 of 3 agents running, no new agent starts until 2 finish" in text
    old = {k: v for k, v in _g(1).items() if k != "running"}  # old state.json: this project's count
    assert "1 of 3 agents (limit 1)" in ops.status_text(cfg, store, board, running=True, gate_info=old)
    assert "Slowing down" not in ops.status_text(cfg, store, board, running=True, gate_info=old)


# --- T-299: one sentence on speed, always ---------------------------------------------------------------

def _pace(cause, allowed=1, **kw):
    return {"kind": cause, "cause": cause, "allowed": allowed, "max": 2, "message": "m", "running": 1,
            "numbers": {"week_pace": "week 38% used, 14% of the week passed, 24 ahead (limit +10)",
                        "session_pace": "session 52% used, 41% of the window passed"}.get(cause, "n"), **kw}


def test_speed_week_pace():
    t = ops.speed_sentence({**_pace("week_pace"), "resume_at": "2026-12-24T09:00:00+00:00"})
    assert t.startswith("Week pacing: week 38% used, 14% of the week passed, 24 ahead (limit +10). 1 of 2 agents")
    assert "full speed again around Thu 09:00" in t


def test_speed_session_pace():
    t = ops.speed_sentence(_pace("session_pace"))
    assert t.startswith("Session pacing: session 52% used") and "when the session catches up" in t


def test_speed_usage_line_and_unknown_usage_and_api_cap():
    gi = {"kind": "stop_line", "allowed": 0, "max": 2, "message": "m", "numbers": "usage 80% reached the 70% line",
          "running": 2}  # old state.json: no cause, mapped from kind
    t = ops.speed_sentence(gi)
    assert t.startswith("Usage line: usage 80% reached the 70% line. Pausing: the 2 running agents finish")
    assert ops.speed_info({**gi, "kind": "usage_unknown"})["cause"] == "unknown_usage"
    assert ops.speed_sentence({**gi, "kind": "api_cap", "running": 0}).startswith("API budget: usage 80%")


def test_speed_paused_by_you():
    assert ops.speed_sentence(None, 0, 2, paused=True).startswith("Paused by you: 0 of 2 agents")
    assert ops.speed_info(_pace("week_pace"), paused=True)["cause"] == "paused"  # your pause wins


def test_speed_no_work_and_same_file_cap():
    assert ops.speed_sentence(None, 1, 2).startswith("No ready work: 1 of 2 agents")
    t = ops.speed_sentence(None, 1, 2, same_file=2)
    assert t.startswith("Same-file cap: 2 tickets wait") and "limits.max_same_file" in t
    assert ops.speed_info(None, 1, 2, same_file=1)["settings"][0] == "limits.max_same_file"


def test_speed_both_windows_limit():
    t = ops.speed_sentence(_pace("week_pace", also="session 52% used, 41% of the window passed"))
    assert t.index("week 38%") < t.index("; also session 52% used")


def test_speed_full_speed_never_empty():
    assert ops.speed_sentence(None, 2, 2) == "Full speed: 2 of 2 agents"
    assert ops.speed_sentence({"kind": "full", "allowed": 2, "max": 2, "message": "m", "running": 2}) \
        == "Full speed: 2 of 2 agents"
    assert ops.speed_sentence(None) == "Full speed"
    assert ops.speed_info(None, 2, 2)["short"] == "Full speed · 2/2"


def test_overview_speed_old_and_new_state(web):
    write_state(None, key=False)  # old state.json: no gate_info, no speed, no windows/cause
    sp = overview(web)["speed"]
    assert sp["text"] and sp["cause"] in ("full", "no_work")
    write_state({**LIMITED, "running": 1})
    sp = overview(web)["speed"]
    assert sp["cause"] == "usage_line" and sp["windows"] == [] and "billing.slow_band" in sp["settings"]
    write_state(LIMITED, running=False)
    assert overview(web)["speed"] is None


def test_dashboard_speed_markup():
    from pathlib import Path
    html = (Path(server.__file__).parent / "static" / "index.html").read_text()
    assert "no total agent cap" not in html
    for hook in ('id="speedPill"', 'id="boardSpeed"', 'id="gateLine"', '<dialog id="speedPanel"', "showModal()",
                 "openSettingsFor(k)"):
        assert hook in html
    assert html.count('aria-controls="speedPanel"') == 3


# --- T-299 review: the ceiling covers every project, not one project's max_parallel -----------------------

def _fake_engine(budget, max_parallel, running):
    from types import SimpleNamespace as NS
    store = NS(active_runs=lambda: [{}] * running, get=lambda k: None)
    return NS(cfg=NS(billing=NS(max_parallel=max_parallel)), budget=budget, store=store, file_capped=0)


def _two_engine_sup(home, total=None, shared=False):
    from types import SimpleNamespace as NS
    from koi import paths
    from test_supervisor_web import supervisor
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text(f"max_agents_total: {total}\n" if total else "")
    sup, _ = supervisor()
    sub = NS(cfg=NS(billing=NS(max_parallel=2)))
    sup.sub_budget = sub if shared else None
    sup.engines = {n: _fake_engine(sub if shared else object(), 2, 2) for n in ("alpha", "beta")}
    return sup


def test_speed_facts_sum_every_project(home):
    f = _two_engine_sup(home).speed_facts()  # two own-budget projects, max_parallel 2 each, 4 running
    assert f["running"] == 4 and f["max"] == 4
    assert ops.speed_sentence(None, running=f["running"], mx=f["max"]) == "Full speed: 4 of 4 agents"
    assert _two_engine_sup(home, total=3).speed_facts()["max"] == 3  # max_agents_total caps the sum
    assert _two_engine_sup(home, shared=True).ceiling() == 2  # one subscription limits its projects together


def test_overview_sums_max_parallel_for_old_state(home):
    from unittest import mock
    write_state(None, key=False)  # old state.json: no speed facts, so the ceiling comes from the projects
    projs = {n: {"name": n, "max_parallel": 2, "active": [{}, {}], "paused": False, "counts": {}} for n in ("a", "b")}
    with mock.patch.object(server.config_mod, "projects", return_value=list(projs)), \
            mock.patch.object(server.config_mod, "load", side_effect=lambda n: n), \
            mock.patch.object(server, "project_summary", side_effect=lambda n, st: projs[n]):
        sp = server.overview()["speed"]
    assert "4 of 4 agents" in sp["text"]


def test_status_text_prefers_speed_facts_over_one_project_gate(cfg):
    from koi.board import Board
    from koi.store import Store
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    gi = {"kind": "full", "allowed": 2, "max": 2, "message": "Running all 2 agents", "running": 2}
    text = ops.status_text(cfg, store, board, running=True, gate_info=gi, speed={"running": 4, "max": 4})
    assert "Full speed: 4 of 4 agents" in text and "of 2 agents" not in text


# --- T-299 review 2: a gate limits only its own scope; the other projects keep their slots -----------------

def test_speed_gate_scaled_to_whole_koi():
    # project A's API budget allows 0 of its 2, project B runs 2 of 2: koi runs 2 of 4, it is not pausing
    gi = {"kind": "api_cap", "cause": "api_cap", "allowed": 0, "max": 2, "message": "m", "numbers": "n"}
    info = ops.speed_info(gi, running=2, mx=4)
    assert info["allowed"] == 2
    assert "2 of 4 agents (limit 2)" in info["text"] and "Pausing" not in info["text"]
    # B running 3 against a whole-koi limit of 3 (gate allows 1 of 2, mx 4): limit 3, no slowing down
    assert "3 of 4 agents (limit 3)" in ops.speed_sentence({**gi, "allowed": 1}, running=3, mx=4)
    # one project only: the gate's numbers are the whole koi's numbers, unchanged
    assert "Pausing" in ops.speed_sentence(gi, running=1, mx=2)


def test_speed_panel_backdrop_only_closes():
    from pathlib import Path
    static = Path(server.__file__).parent / "static"
    html = (static / "index.html").read_text()
    assert '<dialog id="speedPanel" class="speedpanel" aria-labelledby="speedH"><div class="speedbody">' in html
    css = assets.css_bundle().decode()
    assert ".speedpanel .speedbody{padding:16px}" in css and "gate-compact" not in css


# --- T-299 review 3: max_agents_total caps the sum, not the gate's scope ------------------------------------

def test_speed_scaling_with_max_agents_total():
    # total 3, A and B each max_parallel 2 (uncapped 4); A's gate allows 0, B runs 2: limit 2, not slowing down
    gi = {"kind": "api_cap", "cause": "api_cap", "allowed": 0, "max": 2, "message": "m", "numbers": "n",
          "scope_max": 2, "scope_allowed": 0}
    text = ops.speed_sentence(gi, running=2, mx=3, uncapped=4)
    assert "2 of 3 agents (limit 2)" in text and "Slowing down" not in text and "Pausing" not in text
    text = ops.speed_sentence(gi, running=3, mx=3, uncapped=4)
    assert "Slowing down: 3 of 3 agents running, no new agent starts until 1 finishes (limit 2)" in text
    # one project, max_parallel 4, total 2, the gate allows 3: the total is the real ceiling, not limited
    one = {"kind": "session_pace", "cause": "session_pace", "allowed": 2, "max": 2, "message": "m",
           "scope_max": 4, "scope_allowed": 3}
    assert ops.speed_info(one, running=2, mx=2, uncapped=4)["cause"] == "full"
    # without uncapped (old speed facts) the old formula still applies
    assert "2 of 4 agents (limit 2)" in ops.speed_sentence(gi, running=2, mx=4)


def test_gate_info_and_speed_facts_keep_unclamped_sizes(home):
    from koi.budget import Gate
    sup = _two_engine_sup(home, total=3)
    f = sup.speed_facts()
    assert f["max"] == 3 and f["uncapped"] == 4 and sup.ceiling(clamp=False) == 4
    gi = sup._gate_info(Gate(4, "r", kind="session_pace", message="m"), 4)
    assert gi["max"] == 3 and gi["allowed"] == 3 and gi["scope_max"] == 4 and gi["scope_allowed"] == 4
