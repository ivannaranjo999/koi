"""T-221: why koi runs fewer agents: the speed sentence of /api/overview and the `koi status` line."""

from koi.web import assets
from webpage import page_source
import datetime as dt
import json
import subprocess
import sys

from koi import speed
from koi.web import api_board, common
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)
from screens import status

LIMITED = {"kind": "slow_band", "allowed": 1, "max": 3, "reason": "tech reason", "setting": "billing.slow_band",
           "message": "Slowed to 1 of 3 agents: usage is close to your limit", "resume_at": None}


def write_state(gate_info, running=True, key=True):
    data = {"supervisor": {"running": running, "updated": dt.datetime.now(dt.timezone.utc).isoformat()},
            "projects": {}}
    if key:
        data["gate_info"] = gate_info
    common.state_path().parent.mkdir(parents=True, exist_ok=True)
    common.state_path().write_text(json.dumps(data))


def overview(web):
    status, text = call(web + "/api/overview")
    assert status == 200, text
    return json.loads(text)


def test_gate_text_resume_time():
    resume = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()
    assert "back to full about" in speed.gate_text({**LIMITED, "resume_at": resume})
    assert "back to full" not in speed.gate_text({**LIMITED, "resume_at": resume}, with_resume=False)
    assert speed.gate_text(None) == "" and speed.gate_text({"allowed": 3, "max": 3, "message": "x"}) == ""


def test_html_has_speed_line_and_setting_commands(web):
    html = page_source()
    assert 'id="boardSpeed"' in html and "function setCommand(key)" in html


def _g(allowed, **kw):
    return {"kind": "session_pace", "allowed": allowed, "max": 3, "message": "Paused: old", "numbers": "session 52% used, 41% of the window passed", **kw}


def test_gate_text_cases():
    n = "session 52% used, 41% of the window passed"
    assert speed.gate_text(_g(2), running=2) == f"Slowed to 2 of 3 agents: {n}"
    assert speed.gate_text(_g(1), running=0) == f"Slowed to 1 of 3 agents: {n}"
    assert speed.gate_text(_g(1), running=2) == f"Slowing down: 2 agents running, no new agent starts until 1 finishes (limit now 1 of 3: {n})"
    assert speed.gate_text(_g(1), running=3) == f"Slowing down: 3 agents running, no new agent starts until 2 finish (limit now 1 of 3: {n})"
    assert speed.gate_text(_g(0), running=2) == "Pausing: the 2 running agents finish, then koi waits"
    assert speed.gate_text(_g(0), running=1) == "Pausing: the 1 running agent finishes, then koi waits"
    assert speed.gate_text(_g(0), running=0) == "Paused: old"


def test_gate_text_resume_and_old_state():
    resume = "2026-12-16T20:00:00+00:00"
    assert speed.gate_text(_g(0, resume_at=resume), running=2).startswith("Pausing: the 2 running agents finish, then koi waits until ")
    assert "back to full about" in speed.gate_text(_g(2, resume_at=resume), running=1)
    old = {"kind": "slow_band", "allowed": 1, "max": 3, "message": "Slowed to 1 of 3 agents: x"}
    assert speed.gate_text(old) == "Slowed to 1 of 3 agents: x"
    assert speed.gate_text(old, running=2) == "Slowed to 1 of 3 agents: x"  # no numbers: old message
    assert speed.gate_text({**_g(1), "running": 2}).startswith("Slowing down: 2 agents running")


def test_pausing_keeps_until_without_resume_flag():
    resume = "2026-12-16T20:00:00+00:00"
    t = speed.gate_text(_g(0, resume_at=resume), running=1, with_resume=False, with_setting=False)
    assert t.startswith("Pausing: the 1 running agent finishes, then koi waits until ")
    assert "back to full" not in t
    assert "back to full" not in speed.gate_text(_g(2, resume_at=resume), running=1, with_resume=False)


def _detail(*a, **k):
    return speed.speed_info(*a, **k)["detail"]  # T-377: the long wording lives in `detail`; `text` is the short headline


def test_gate_info_of():
    from koi.budget import Gate
    resume = dt.datetime(2026, 12, 16, 20, 0, tzinfo=dt.timezone.utc)
    gi = speed.gate_info_of(Gate(1, "why", resume, "session_pace", "Slowed to 1 of 3 agents: x", "billing.pace",
                               "session 52% used"), 3, 2)
    assert gi == {"kind": "session_pace", "allowed": 1, "max": 3, "message": "Slowed to 1 of 3 agents: x",
                  "reason": "why", "numbers": "session 52% used", "resume_at": resume.isoformat(),
                  "setting": "billing.pace", "running": 2, "cause": "session_pace", "windows": [], "also": "", "window": "", "line": None}
    assert speed.gate_info_of(Gate(5, "ok"), 3, 0)["kind"] == "full"
    assert speed.gate_text(gi).startswith("Slowing down: 2 agents running")


def test_status_text_prefers_supervisor_running_total(cfg):
    from koi.board import Board
    from koi.store import Store
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    store.add_run("T-001", "programmer", "sonnet")  # 1 run in this project, 3 across projects
    text = status(cfg, store, board, running=True, gate_info={**_g(1), "running": 3})
    assert speed.speed_info({**_g(1), "running": 3})["detail"].count("Slowing down: 3 of 3 agents running, no new agent starts until 2 finish") == 1
    old = {k: v for k, v in _g(1).items() if k != "running"}  # old state.json: this project's count
    assert "1 of 3 agents (limit 1)" in speed.speed_info(old, running=1)["detail"]
    assert "Slowing down" not in speed.speed_info(old, running=1)["detail"]


# --- T-299: one sentence on speed, always ---------------------------------------------------------------

def _pace(cause, allowed=1, **kw):
    return {"kind": cause, "cause": cause, "allowed": allowed, "max": 2, "message": "m", "running": 1,
            "numbers": {"week_pace": "week 38% used, 14% of the week passed, 24 ahead (limit +10)",
                        "session_pace": "session 52% used, 41% of the window passed"}.get(cause, "n"), **kw}


def test_speed_week_pace():
    t = _detail({**_pace("week_pace"), "resume_at": "2026-12-24T09:00:00+00:00"})
    assert t.startswith("Week pacing: week 38% used, 14% of the week passed, 24 ahead (limit +10). 1 of 2 agents")
    assert "full speed again around Thu 09:00" in t


def test_speed_session_pace():
    t = _detail(_pace("session_pace"))
    assert t.startswith("Session pacing: session 52% used") and "when the session catches up" in t


def test_speed_usage_line_and_unknown_usage_and_api_cap():
    gi = {"kind": "stop_line", "allowed": 0, "max": 2, "message": "m", "numbers": "usage 80% reached the 70% line",
          "running": 2}  # old state.json: no cause, mapped from kind
    t = _detail(gi)
    assert t.startswith("Usage line: usage 80% reached the 70% line. Pausing: the 2 running agents finish")
    assert speed.speed_info({**gi, "kind": "usage_unknown"})["cause"] == "unknown_usage"
    assert _detail({**gi, "kind": "api_cap", "running": 0}).startswith("API budget: usage 80%")


def test_speed_paused_by_you():
    assert speed.speed_info(None, 0, 2, paused=True)["text"] == "Paused by you."
    assert "koi resume" in _detail(None, 0, 2, paused=True)
    assert speed.speed_info(_pace("week_pace"), paused=True)["cause"] == "paused"  # your pause wins


def test_speed_no_work_and_same_file_cap():
    assert _detail(None, 1, 2).startswith("No ready work: 1 of 2 agents")
    t = _detail(None, 1, 2, same_file=2)
    assert t.startswith("Same-file cap: 2 tickets wait") and "limits.max_same_file" in t
    assert speed.speed_info(None, 1, 2, same_file=1)["settings"][0] == "limits.max_same_file"


def test_speed_both_windows_limit():
    t = _detail(_pace("week_pace", also="session 52% used, 41% of the window passed"))
    assert t.index("week 38%") < t.index("; also session 52% used")


def test_speed_full_speed_never_empty():
    assert speed.speed_sentence(None, 2, 2) == "Full speed: 2 of 2 agents."
    assert speed.speed_sentence({"kind": "full", "allowed": 2, "max": 2, "message": "m", "running": 2}) \
        == "Full speed: 2 of 2 agents."
    assert speed.speed_sentence(None) == "Full speed."
    assert speed.speed_info(None, 2, 2)["short"] == "Full speed · 2/2"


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
    html = page_source()
    assert "no total agent cap" not in html
    for hook in ('id="speedPill"', 'id="boardSpeed"', '<dialog id="speedPanel"', "showModal()",
                 "copyText(cmds[i]", 'id="speedSay"'):
        assert hook in html
    assert html.count('aria-controls="speedPanel"') == 2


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
    assert speed.speed_sentence(None, running=f["running"], mx=f["max"]) == "Full speed: 4 of 4 agents."
    assert _two_engine_sup(home, total=3).speed_facts()["max"] == 3  # max_agents_total caps the sum
    assert _two_engine_sup(home, shared=True).ceiling() == 2  # one subscription limits its projects together


def test_overview_sums_max_parallel_for_old_state(home):
    from unittest import mock
    write_state(None, key=False)  # old state.json: no speed facts, so the ceiling comes from the projects
    projs = {n: {"name": n, "max_parallel": 2, "active": [{}, {}], "paused": False, "counts": {}} for n in ("a", "b")}
    with mock.patch.object(api_board.config_mod, "projects", return_value=list(projs)), \
            mock.patch.object(api_board.config_mod, "load", side_effect=lambda n: n), \
            mock.patch.object(api_board, "project_summary", side_effect=lambda n, st: projs[n]):
        sp = api_board.overview()["speed"]
    assert "4 of 4 agents" in sp["text"]


def test_status_text_prefers_speed_facts_over_one_project_gate(cfg):
    from koi.board import Board
    from koi.store import Store
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    gi = {"kind": "full", "allowed": 2, "max": 2, "message": "Running all 2 agents", "running": 2}
    text = status(cfg, store, board, running=True, gate_info=gi, speed={"running": 4, "max": 4})
    assert "0/4" in text.splitlines()[0] and "/2" not in text  # the running count comes from the queue


# --- T-299 review 2: a gate limits only its own scope; the other projects keep their slots -----------------

def test_speed_gate_scaled_to_whole_koi():
    # project A's API budget allows 0 of its 2, project B runs 2 of 2: koi runs 2 of 4, it is not pausing
    gi = {"kind": "api_cap", "cause": "api_cap", "allowed": 0, "max": 2, "message": "m", "numbers": "n"}
    info = speed.speed_info(gi, running=2, mx=4)
    assert info["allowed"] == 2
    assert "2 of 4 agents (limit 2)" in info["detail"] and "Pausing" not in info["detail"]
    # B running 3 against a whole-koi limit of 3 (gate allows 1 of 2, mx 4): limit 3, no slowing down
    assert "3 of 4 agents (limit 3)" in _detail({**gi, "allowed": 1}, running=3, mx=4)
    # one project only: the gate's numbers are the whole koi's numbers, unchanged
    assert "Pausing" in _detail(gi, running=1, mx=2)


def test_speed_panel_backdrop_only_closes():
    html = page_source()
    assert '<dialog id="speedPanel" class="speedpanel" aria-labelledby="speedH"><div class="speedbody">' in html
    css = assets.css_bundle().decode()
    assert ".speedpanel .speedbody{padding:24px 28px}" in css and "gate-compact" not in css


# --- T-299 review 3: max_agents_total caps the sum, not the gate's scope ------------------------------------

def test_speed_scaling_with_max_agents_total():
    # total 3, A and B each max_parallel 2 (uncapped 4); A's gate allows 0, B runs 2: limit 2, not slowing down
    gi = {"kind": "api_cap", "cause": "api_cap", "allowed": 0, "max": 2, "message": "m", "numbers": "n",
          "scope_max": 2, "scope_allowed": 0}
    text = _detail(gi, running=2, mx=3, uncapped=4)
    assert "2 of 3 agents (limit 2)" in text and "Slowing down" not in text and "Pausing" not in text
    text = _detail(gi, running=3, mx=3, uncapped=4)
    assert "Slowing down: 3 of 3 agents running, no new agent starts until 1 finishes (limit 2)" in text
    # one project, max_parallel 4, total 2, the gate allows 3: the total is the real ceiling, not limited
    one = {"kind": "session_pace", "cause": "session_pace", "allowed": 2, "max": 2, "message": "m",
           "scope_max": 4, "scope_allowed": 3}
    assert speed.speed_info(one, running=2, mx=2, uncapped=4)["cause"] == "full"
    # without uncapped (old speed facts) the old formula still applies
    assert "2 of 4 agents (limit 2)" in _detail(gi, running=2, mx=4)


def test_gate_info_and_speed_facts_keep_unclamped_sizes(home):
    from koi.budget import Gate
    sup = _two_engine_sup(home, total=3)
    f = sup.speed_facts()
    assert f["max"] == 3 and f["uncapped"] == 4 and sup.ceiling(clamp=False) == 4
    gi = sup._gate_info(Gate(4, "r", kind="session_pace", message="m"), 4)
    assert gi["max"] == 3 and gi["allowed"] == 3 and gi["scope_max"] == 4 and gi["scope_allowed"] == 4


def test_the_status_view_works_without_the_command_line():
    """It once imported `koi.commands` while drawing, which fails unless `koi.cli` is loaded first (test order)."""
    code = ("import sys; from koi.views import status; from types import SimpleNamespace as N; import tempfile, pathlib;"
            "from koi.board import Board; from koi.store import Store; d = pathlib.Path(tempfile.mkdtemp());"
            "(d / 'b').mkdir(); status.work(Store(d / 'k.db'), Board(d / 'b'), [], False);"
            "sys.exit('koi.cli' in sys.modules)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
