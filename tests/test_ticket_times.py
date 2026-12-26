"""T-520: where a ticket's time went, as steps with sums, in `koi show --full` and in the dashboard's ticket view."""
import datetime as dt
import json
import shutil
import subprocess

import pytest

from koi import config as config_mod, ticket_times
from koi.board import Board
from koi.store import Store
from koi.views import ticket as view
from koi.web import assets
from koi.web.api_board import ticket_detail

from test_supervisor_web import home, web  # noqa: F401  (fixtures)

T0 = dt.datetime(2026, 12, 20, 10, 0, tzinfo=dt.timezone.utc)


def at(minutes):
    return (T0 + dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")


def run(rid, role, start, end, status="finished", outcome="success", cost=0.5):
    return {"id": rid, "role": role, "started_at": at(start), "ended_at": None if end is None else at(end),
            "status": status, "outcome": outcome, "cost_usd": cost}


def merge(end, **timings):
    return {"kind": "merge", "choice": "merged", "ts": at(end), "data": {"timings": timings} if timings else {}}


def build(runs, decisions=(), now=600):
    return ticket_times.build(runs, decisions, T0 + dt.timedelta(minutes=now))


def brief(times):
    return [(s.label, s.seconds) for s in times.steps]


def test_retry_wait_and_merge_in_order_and_the_sums_match():
    runs = [run(3, "programmer", 50, 70), run(2, "reviewer", 20, 30, outcome="changes"), run(1, "programmer", 0, 20)]
    t = build(runs, [merge(82, fetch_merge=20, verify=90.0, push=10), {"kind": "merge", "choice": "parked", "ts": at(71)},
                     {"kind": "model", "choice": "opus", "ts": at(0)}])
    assert brief(t) == [("programmer", 1200), ("reviewer", 600), ("waiting", 1200), ("programmer, try 2", 1200),
                        ("waiting", 600), ("merge", 120)]
    assert (t.working, t.waiting) == (3120, 1800) and t.working + t.waiting == 82 * 60
    gap, last = t.steps[2], t.steps[-1]
    assert (gap.start, gap.end, gap.outcome, gap.cost) == (at(30), at(50), "", None)
    assert (last.start, last.end, last.outcome) == (at(80), at(82), "merged")


def test_running_step_counts_up_to_now():
    t = build([run(1, "builder", 0, None, status="running", outcome=None, cost=0)], now=15)
    s = t.steps[0]
    assert (s.seconds, s.running, s.outcome, s.end) == (900, True, "running", None) and s.cost is None
    assert (t.working, t.waiting) == (900, 0)


def test_overlap_counts_once_and_short_gaps_are_left_out():
    t = build([run(1, "reviewer", 0, 30), run(2, "tester", 10, 20), run(3, "command", 30.5, 40), run(4, "tester", 41, 42)])
    assert [s.label for s in t.steps] == ["reviewer", "tester", "command", "waiting", "tester, try 2"]
    assert t.waiting == 60 and t.working == 30 * 60 + 9.5 * 60 + 60


def test_unknown_ends_and_starts_claim_no_wait():
    t = build([run(1, "programmer", 0, None, outcome=None), run(2, "reviewer", 60, 70)], [merge(90)])
    assert brief(t) == [("programmer", None), ("reviewer", 600), ("merge", None)]
    assert t.steps[0].outcome == "finished" and (t.working, t.waiting) == (600, 0)
    odd = {**run(1, "tester", 0, 1), "started_at": "?"}
    assert brief(build([odd], [{"kind": "merge", "choice": "merged", "ts": None, "data": "x"}])) == [
        ("merge", None), ("tester", None)]  # a step without any time comes first
    assert build([run(1, "tester", 0, None)]).working is None
    assert build([]).to_dict() == {"steps": [], "working": 0, "waiting": 0}


@pytest.fixture
def filled(web):
    cfg = config_mod.load("webby")
    board, store = Board.for_config(cfg), Store(cfg.db_path)
    worked, fresh = board.create("worked", status="in_progress"), board.create("fresh")
    for role, start, end in (("programmer", 0, 20), ("programmer", 85, 90), ("reviewer", 91, None)):
        rid = store.add_run(worked.id, role, "sonnet")
        store.update_run(rid, started_at=at(start), ended_at=end and at(end), status="finished", outcome="success")
    return cfg, board, store, worked.id, fresh.id


def test_show_full_prints_the_steps(filled):
    cfg, board, store, worked, fresh = filled
    lines = view.render(cfg, board, store, worked).split("TIME\nSTEP", 1)[1].splitlines()
    assert lines[2].split() == ["waiting", "2026-12-20", "10:20", "1", "h", "05", "min", "-", "-"]
    assert lines[3].startswith("programmer, try 2")
    assert lines[5].split() == ["reviewer", "2026-12-20", "11:31", "-", "success", "$0.00"]
    assert lines[6] == "working 25 min, waiting 1 h 06 min"
    assert max(map(len, lines)) <= 80
    assert "TIME\nSTEP" not in view.render(cfg, board, store, fresh)


def test_api_sends_iso_times_and_seconds(filled):
    cfg, _, _, worked, fresh = filled
    times = ticket_detail(cfg.name, worked)["times"]
    assert times["waiting"] == 3960 and times["steps"][2]["label"] == "programmer, try 2"
    assert dt.datetime.fromisoformat(times["steps"][1]["start"]) == T0 + dt.timedelta(minutes=20)
    assert ticket_detail(cfg.name, fresh)["times"]["steps"] == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_page_rows():
    core = (assets.JS_DIR / "core.js").read_text()
    script = """
const el = (tag, attrs={}, ...kids) => ({tag, attrs, kids:kids.flat().filter(k=>k!=null)});
const text = n => n.kids ? n.kids.map(text).join("") : String(n);
""" + core[core.index("// One time format for the whole dashboard"):core.index("const SUB_COST_LABEL")] + (
        assets.JS_DIR / "tickettimes.js").read_text()
    times = build([run(1, "tester", 0, 30), run(2, "tester", 90, None, outcome="lost")]).to_dict()
    script += f"""
const box = ticketTimes({json.dumps(times)}), rows = box.kids[1].kids;
console.log(JSON.stringify({{sum:text(box.kids[0]), none:[ticketTimes(null), ticketTimes({{steps:[]}})],
  rows:rows.map(r=>[r.attrs.class, text(r.kids[0]), r.kids[1].kids[0].attrs.style, text(r.kids[2])])}}));"""
    out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=30,
                         env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LC_ALL": "en_US.UTF-8"})
    assert out.returncode == 0, out.stderr[-800:]
    got = json.loads(out.stdout)
    assert got["sum"] == "Working 30 min, waiting 1 hr." and got["none"] == [None, None]
    assert got["rows"] == [["tstep run", "tester", "width:50.0%", "30 min"], ["tstep waiting", "waiting", "width:100.0%", "1 hr"],
                           ["tstep run", "tester, try 2", "width:0.0%", "-"]]
