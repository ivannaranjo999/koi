"""T-307: resolver budget per ticket (`limits.max_resolver_runs`) and the resolver only at the head of the queue."""

import json
import textwrap

from conftest import settle
from test_conflicts import _replace, _roles, _scenario, resolving_agent
from test_merge_parked import _clean_ticket

from koi import config as config_mod
from koi import paths


def _conflicted(cfg, tmp_path):
    return _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                     {"app.py": _replace(1, "feature\n")})


def _spend(e, tid, runs):
    e.store.set(f"resolver_runs:{tid}", json.dumps({"runs": runs, "cost": 0.5}))


def test_successful_resolver_run_counts_toward_the_budget(cfg, tmp_path):
    e, t, _ = _conflicted(cfg, tmp_path)
    assert e._resolver_runs(t.id) == {"runs": 0, "cost": 0.0}
    e.merge(t)
    settle(e)
    assert _roles(e) == ["resolver"]
    e.check_runs()
    settle(e)
    settle(e)
    assert e.board.get(t.id).status == "done"
    spent = e._resolver_runs(t.id)
    assert spent["runs"] == 1 and spent["cost"] > 0
    # the counter lives in the store: a fresh engine on the same DB still sees it
    assert json.loads(e.store.get(f"resolver_runs:{t.id}"))["runs"] == 1


def test_budget_spent_goes_first_and_a_remaining_conflict_needs_a_human(cfg, tmp_path):
    e, t, _ = _conflicted(cfg, tmp_path)
    bug = _clean_ticket(e, cfg, "Bug", kind="bug")
    _spend(e, t.id, 3)
    assert [x.id for x in e._merge_order("origin/main")][0] == t.id  # ahead of bugs too
    e.merge(t)
    settle(e)
    assert e.runner.started == []
    t2 = e.board.get(t.id)
    assert t2.status == "needs_human"
    assert "conflicts in app.py; resolver budget 3 of 3 spent" in t2.path.read_text()
    assert e.board.get(bug.id).status == "ready_to_merge"


def test_zero_means_unlimited(cfg, tmp_path):
    cfg.limits.max_resolver_runs = 0
    e, t, _ = _conflicted(cfg, tmp_path)
    _spend(e, t.id, 50)
    e.merge(t)
    settle(e)
    assert _roles(e) == ["resolver"]
    assert e._resolver_runs(t.id)["runs"] == 51


def test_no_resolver_while_not_the_head_then_at_the_head(cfg, tmp_path):
    e, t, _ = _conflicted(cfg, tmp_path)
    clean = _clean_ticket(e, cfg)  # merges cleanly: it is the head
    e.merge(t)
    settle(e)
    assert e.runner.started == []
    t2 = e.board.get(t.id)
    assert t2.status == "ready_to_merge" and "waits for its turn to be resolved" in t2.path.read_text()
    e.merge(e.board.get(t.id))  # logged once
    settle(e)
    assert e.board.get(t.id).path.read_text().count("waits for its turn to be resolved") == 1
    e.sync_remote(force=True)  # the clean one lands, then the conflicted one is the head
    settle(e)
    e.sync_remote(force=True)
    settle(e)
    assert e.board.get(clean.id).status == "done"
    assert _roles(e) == ["resolver"]
    assert e.store.get(f"merge_wait:{t.id}") is None


def test_integrate_conflict_does_not_start_the_resolver(cfg, tmp_path):
    e, t, _ = _conflicted(cfg, tmp_path)
    assert e._integrate_apply(t, t.meta["branch"], None, "conflict", "app.py") == "conflict"
    settle(e)
    assert e.runner.started == []
    t2 = e.board.get(t.id)
    assert t2.meta.get("conflict_with_base") is True and t2.status == "ready_to_merge"


def test_old_config_gets_the_default_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    path = paths.project_config("old")
    path.parent.mkdir(parents=True)
    path.write_text(textwrap.dedent(f"""\
        project: {{name: old, repo: {tmp_path}}}
        limits: {{max_bounces: 2}}
        """))
    assert config_mod.load("old").limits.max_resolver_runs == 3
