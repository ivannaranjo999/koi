"""Overhead report (no AI) on a seeded temp store: stages, split/unsplit, overlap, missing stream."""

import datetime as dt
import json

import pytest

from koi import cli, config as config_mod, overhead, projects
from koi.board import Board
from koi.store import Store

T0 = dt.datetime(2026, 1, 1, 10, 0, tzinfo=dt.timezone.utc)


def at(minutes):
    return (T0 + dt.timedelta(minutes=minutes)).isoformat()


def run(store, ticket, role, cost, start, end, **f):
    rid = store.add_run(ticket, role, "sonnet")
    store.update_run(rid, cost_usd=cost, status="finished", started_at=at(start), ended_at=at(end), **f)
    return rid


def mk(board, **meta):
    return board.create("t", **meta).id


@pytest.fixture
def env(cfg):
    return Store(cfg.db_path), Board(cfg.board_dir)


def test_stage_tokens_cache_share_and_missing_stream(env, tmp_path):
    store, _ = env
    run(store, "T-001", "programmer", 1.0, 0, 10, input_tokens=100, cache_read_tokens=300,
        output_tokens=50, num_turns=7, workdir=str(tmp_path / "nope"))
    rep = overhead.report(store, None)
    s = rep["stages"][0]
    assert (s["tokens"], s["cache_share"], s["turns"]) == (450, 0.75, 7)
    assert s["turns_before_edit"] is None
    assert "edit=n/a" in overhead.report_text(rep)


def test_turns_before_first_edit_from_stream(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    ev = lambda *names: {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": n} for n in names]}}
    lines = [ev("Read"), ev("Grep"), ev("Edit"), ev("Edit")]
    (out / "stream.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    assert overhead.turns_before_first_edit(str(tmp_path)) == 3
    (out / "stream.jsonl").write_text(json.dumps(ev("Read")))
    assert overhead.turns_before_first_edit(str(tmp_path)) is None


def test_split_vs_unsplit(env):
    store, board = env
    p = mk(board)
    c1 = mk(board, parent=p, bounces=2)
    c2 = mk(board, parent=p)
    u = mk(board, bounces=1)
    run(store, p, "planner", 0.5, 0, 1, quality=1)
    run(store, c1, "programmer", 2.0, 0, 1, quality=1)
    run(store, c2, "programmer", 1.5, 0, 1, quality=0)
    run(store, u, "programmer", 3.0, 0, 1)
    sp = overhead.report(store, board)["split"]
    assert sp["split"]["units"] == 1 and sp["split"]["tickets"] == 3
    assert sp["split"]["avg_cost"] == pytest.approx(4.0) and sp["split"]["avg_bounces"] == 2
    assert sp["split"]["quality"] == pytest.approx(0.67)
    assert sp["unsplit"]["units"] == 1 and sp["unsplit"]["avg_cost"] == pytest.approx(3.0)
    assert sp["unsplit"]["quality"] is None


def test_overlap_needs_time_and_shared_touches(env):
    store, board = env
    a = mk(board, touches=["src/koi/engine.py"])
    b = mk(board, touches=["src/koi/*.py"])
    c = mk(board, touches=["src/koi/engine.py"])  # same file but runs later
    d = mk(board, touches=["docs/x.md"])
    run(store, a, "programmer", 1, 0, 30)
    run(store, b, "programmer", 1, 10, 40)
    run(store, b, "resolver", 0.25, 41, 42)
    run(store, c, "programmer", 1, 100, 110)
    run(store, d, "programmer", 1, 0, 40)
    store.event("conflict", "resolution=resolver files=src/koi/engine.py", b)
    o = overhead.report(store, board)["overlap"]
    assert [p["tickets"] for p in o["pairs"]] == [[a, b]]
    assert o["resolver_runs"] == 1 and o["resolver_cost"] == pytest.approx(0.25)
    assert o["conflicts"] == 1


def test_empty_store(env):
    store, board = env
    rep = overhead.report(store, board)
    assert rep["stages"] == [] and rep["split"]["split"]["avg_cost"] is None
    assert "no finished runs" in overhead.report_text(rep)


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def test_cli_cost_overhead_and_models(proj, capsys):
    assert cli.main(["cost", "--overhead"]) == 0
    assert "No finished runs" in capsys.readouterr().out
    store = Store(proj.db_path)
    rid = store.add_run("T-001", "programmer", "sonnet")
    store.update_run(rid, cost_usd=1.0, status="finished", input_tokens=10, cache_read_tokens=30)
    assert cli.main(["cost", "--overhead", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["stages"][0]["cache_share"] == 0.75
    assert cli.main(["cost", "--overhead"]) == 0
    assert "SPLIT VS UNSPLIT" in capsys.readouterr().out
    assert cli.main(["models", "--json"]) == 0
    assert "overhead" in json.loads(capsys.readouterr().out)


def test_conflicts_limited_to_period(env):
    store, board = env
    a = mk(board, touches=["src/koi/engine.py"])
    b = mk(board, touches=["src/koi/engine.py"])
    cutoff = "2999-01-01T00:00:00+00:00"
    for t, (s, e) in ((a, ("00:00", "00:30")), (b, ("00:10", "00:40"))):
        rid = store.add_run(t, "programmer", "sonnet")
        store.update_run(rid, cost_usd=1, status="finished",
                         started_at=f"2999-01-01T{s}:00+00:00", ended_at=f"2999-01-01T{e}:00+00:00")
    # The conflict event carries the current time, so it lies before the cutoff.
    store.event("conflict", "resolution=resolver files=src/koi/engine.py", b)
    rows = overhead._runs(store, cutoff)
    assert len(rows) == 2
    assert overhead.overlaps(rows, board, store)["conflicts"] == 1
    assert overhead.overlaps(rows, board, store, since_iso=cutoff)["conflicts"] == 0
    rep = overhead.report(store, board, since_iso=cutoff)
    assert rep["overlap"]["pairs"] and rep["overlap"]["conflicts"] == 0


@pytest.mark.parametrize("use_repo", [False, True])
def test_overlap_ignores_changelog_only_share(env, tmp_path, use_repo):
    store, board = env
    repo = tmp_path if use_repo else None  # tmp_path is not a git repo: CHANGELOG.md still recognised
    a = mk(board, touches=["CHANGELOG.md", "a.py"])
    b = mk(board, touches=["CHANGELOG.md", "b.py"])
    run(store, a, "programmer", 1, 0, 30)
    run(store, b, "programmer", 1, 10, 40)
    store.event("conflict", "resolution=resolver files=CHANGELOG.md", b)
    o = overhead.overlaps(overhead._runs(store, None), board, store, repo=repo)
    assert o["pairs"] == [] and o["conflicts"] == 0
    assert overhead.report(store, board, repo=repo)["overlap"]["pairs"] == []


@pytest.mark.parametrize("use_repo", [False, True])
def test_overlap_real_shared_file_without_changelog(env, tmp_path, use_repo):
    store, board = env
    repo = tmp_path if use_repo else None
    a = mk(board, touches=["CHANGELOG.md", "a.py", "src/x.py"])
    b = mk(board, touches=["CHANGELOG.md", "b.py", "src/x.py"])
    run(store, a, "programmer", 1, 0, 30)
    run(store, b, "programmer", 1, 10, 40)
    o = overhead.overlaps(overhead._runs(store, None), board, store, repo=repo)
    assert o["pairs"] == [{"tickets": [a, b], "shared": ["src/x.py"]}]


def test_verify_saved_minutes_sum_and_missing_data(env):
    store, board = env
    store.decision("merge", "merged", "old merge", "T-1", None)  # old decision without data
    store.decision("merge", "merged", "ran", "T-2", {"verify": "ran", "timings": {"verify": 60.0}})
    store.decision("merge", "merged", "reused", "T-3", {"verify": "reused", "saved_s": 90.0, "timings": {}})
    store.decision("merge", "merged", "reused", "T-4", {"verify": "reused", "saved_s": 30.0})
    rep = overhead.report(store, board)
    assert rep["verify_saved_min"] == 2.0
    assert "minutes saved" in overhead.report_text(rep)
    assert overhead.verify_saved_min(store, "2999-01-01T00:00:00+00:00") == 0.0


def test_merge_timing_text_and_why(env):
    from koi import ops
    store, _ = env
    store.decision("merge", "merged", "old", "T-1", None)
    store.decision("merge", "merged", "new", "T-2", {"verify": "reused", "saved_s": 120.0,
                                                    "timings": {"fetch_merge": 3.2, "push": 1.0}})
    assert ops.merge_timing_text(store.decisions("T-1")[0]) == ""
    out = ops.decisions_text(store, "T-2")
    assert "Merge timing: fetch_merge 3s, push 1s (verify reused, saved ~2.0 min)" in out
    assert "Merge timing" not in ops.decisions_text(store, "T-1")
    assert ops.merge_timing_text({"kind": "merge", "data": {"timings": "bad"}}) == ""


def test_merge_timing_text_orders_steps_and_marks_sub_second():
    from koi.ops import merge_timing_text
    d = {"kind": "merge", "data": {"timings": {"push": 0.3, "verify": 41.2, "fetch_merge": 2.4}, "verify": "ran"}}
    assert merge_timing_text(d) == "Merge timing: fetch_merge 2s, verify 41s, push <1s (verify ran)"
    assert merge_timing_text("not a dict") == "" and merge_timing_text({"kind": "merge"}) == ""


def test_resolver_runs_saved_counts_replayed_and_kept(env):
    store, board = env
    store.decision("merge", "merged", "a", "T-1", {"conflict": "replayed"})
    store.decision("merge", "merged", "b", "T-2", {"conflict": "resolver", "kept_resolution": True})
    store.decision("merge", "merged", "c", "T-3", {"conflict": "resolver"})
    store.decision("merge", "merged", "d", "T-4", None)
    rep = overhead.report(store, board)
    assert rep["resolver_runs_saved"] == 2
    assert "Resolver runs saved: 2" in overhead.report_text(rep)
    assert overhead.resolver_runs_saved(store, "2999-01-01T00:00:00+00:00") == 0


def test_ticket_resolver_counter_and_fallback(env):
    store, _ = env
    assert overhead.ticket_resolver(store, "T-1", 3) is None
    run(store, "T-1", "resolver", 0.10, 0, 5)
    run(store, "T-1", "resolver", 0.20, 10, 15)
    run(store, "T-1", "programmer", 1.0, 20, 30)
    r = overhead.ticket_resolver(store, "T-1", 3)  # no counter key: counts runs rows
    assert r["text"] == "resolver runs 2 of 3 ($0.30)"
    store.set("resolver_runs:T-1", json.dumps({"runs": 3, "cost": 0.5}))
    assert overhead.ticket_resolver(store, "T-1", 0)["text"] == "resolver runs 3 of unlimited ($0.50)"


def test_resolver_block_weekly_spend_and_redone(env):
    store, _ = env
    run(store, "T-1", "resolver", 0.25, 0, 5)
    for _ in range(3):
        store.event("conflict", "resolution=resolver files=a.py", "T-1")
    store.event("conflict", "resolution=resolver files=a.py", "T-2")
    store.event("conflict", "resolution=auto files=a.py", "T-3")
    b = overhead.resolver_block(store, now=T0 + dt.timedelta(days=1))
    assert b == {"weekly_cost": 0.25, "redone_resolutions": 2}
    assert overhead.resolver_block(store, now=T0 + dt.timedelta(days=9))["weekly_cost"] == 0
    assert "Resolver spend (7 days): $0.25; redone resolutions: 2" in overhead.report_text(
        {"stages": [], "resolver_runs_saved": 0, "resolver": b})


def test_why_shows_resolver_line(env):
    from koi import ops
    store, _ = env
    store.decision("merge", "merged", "x", "T-1", None)
    out = ops.decisions_text(store, "T-1", resolver="resolver runs 1 of 3 ($0.10)")
    assert out.endswith("resolver runs 1 of 3 ($0.10)")
    assert "resolver runs" not in ops.decisions_text(store, "T-1")
