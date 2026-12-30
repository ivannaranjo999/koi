"""`role: programmer` on a ticket means the builder; runs of roles koi no longer has still show (T-556)."""

import pytest

from koi import cli, config as config_mod, damage_report, ops_cost, projects, prompts
from koi.board import Board
from koi.engine_parts.common import role_for, run_role
from koi.store import Store
from koi.workflow import PRESETS, parse_workflow, preset

from engine_helpers import FixedBudget, happy_agent, make_engine, no_resolver, settle
from test_conflicts import _replace, _scenario
from workflows import planner_roles, short

OLD = ("planner", "programmer", "tester")


def _started(e):
    return [role for role, _ in e.runner.started]


@pytest.mark.parametrize("status", ["backlog", "planned", "in_progress"])
def test_a_programmer_ticket_starts_a_builder(cfg, status):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job", status=status, role="programmer")
    e.schedule()
    assert _started(e) == ["builder"]
    now = e.board.get(t.id)
    assert (now.status, now.role) == ("in_progress", "programmer")


def test_sent_back_by_the_review_a_builder_runs_again(cfg):
    e = make_engine(cfg, lambda role, spec: happy_agent(role, spec, verdicts=["request_changes"]))
    t = e.board.create("Job", status="planned", role="programmer")
    for _ in range(2):  # built, then rejected
        e.schedule()
        e.check_runs()
    back = e.board.get(t.id)
    assert back.status == "in_progress" and "back to the builder" in back.body
    e.schedule()
    assert _started(e) == ["builder", "reviewer", "builder"]


def test_a_merge_conflict_starts_a_builder_and_is_counted_as_builder(cfg, tmp_path, monkeypatch):
    e, t, _ = _scenario(cfg, tmp_path, happy_agent, {"app.py": _replace(1, "base\n")}, {"app.py": _replace(1, "feature\n")})
    e.board.update(t.id, role="programmer")
    no_resolver(monkeypatch)
    e.merge(e.board.get(t.id))
    settle(e)
    back = e.board.get(t.id)
    assert back.status == "in_progress" and "back to the builder to rebase" in back.body
    assert ops_cost.conflict_totals(e.store)["builder"]["count"] == 1 and e.store.ai_merged(t.id)
    e.schedule()
    assert ("builder", t.id) in e.runner.started


def test_no_resolver_the_floor_is_the_builders(cfg):
    e = make_engine(cfg, happy_agent, FixedBudget(0))
    t = e.board.create("Job", status="in_progress", role="programmer", complexity="small")
    e._replan(t, "reviewer requested changes, 3 times in a row")
    assert set(e.board.get(t.id).meta["min_tiers"]) == {"builder"}


def test_no_stage_starts_a_programmer(cfg):
    assert [run_role(r) for r in ("programmer", "auto", "builder", "uiux", "")] == ["builder"] * 3 + ["uiux", "builder"]
    board = Board(cfg.board_dir)
    for wf in (*map(preset, PRESETS), planner_roles(), parse_workflow(short())):
        for status in wf.ids:
            for role in ("programmer", "uiux", "auto"):
                assert role_for(board.create("x", status=status, role=role), wf) != "programmer"


def test_a_programmer_stage_is_a_role_of_your_own(cfg):
    wf = parse_workflow([{"id": "backlog", "roles": ["programmer"]}, {"id": "done", "kind": "automatic"}])
    assert not wf.stages[0].writes_code
    assert "programmer" not in prompts.builtin_roles()
    with pytest.raises(ValueError, match="unknown role 'programmer'"):
        prompts.system_prompt("programmer")


def test_old_and_new_conflicts_are_one_kind(cfg):
    store = Store(cfg.db_path)
    store.event("conflict", "resolution=programmer files=a.py", "T-1")
    store.event("conflict", "resolution=builder files=a.py", "T-2")
    totals = ops_cost.conflict_totals(store)
    assert set(totals) == {"none", "auto", "resolver", "builder"} and totals["builder"]["count"] == 2
    assert store.ai_merged("T-1") and store.ai_merged("T-2") and not store.ai_merged("T-3")


@pytest.fixture
def old_project(repo, monkeypatch):
    """A finished ticket of an older koi: one run per role that is gone."""
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    cfg = config_mod.load(projects.init_project(repo, "demo").name)
    monkeypatch.chdir(repo)
    t = Board(cfg.board_dir).create("Old work", status="done", role="programmer")
    store = Store(cfg.db_path)
    for role in OLD:
        rid = store.add_run(t.id, role, "sonnet", complexity="medium", model_reason="default routing")
        store.update_run(rid, status="finished", outcome="success", cost_usd=0.5, quality=1, num_turns=9)
    return cfg, t.id


@pytest.mark.parametrize("command", [["get", "cost"], ["get", "models", "-a"], ["get", "models", "-o", "json"], ["describe", "T-1"],
                                     ["get", "T-1"], ["get", "runs"]], ids=" ".join)
def test_runs_of_removed_roles_still_show(old_project, capsys, command):
    assert cli.main(command) == 0
    out = capsys.readouterr().out
    if command != ["get", "T-1"]:
        assert [r for r in OLD if r not in out] == []


def test_later_damage_still_finds_the_programmer_run(old_project):
    cfg, tid = old_project
    assert [r["role"] for r in damage_report._build_runs(Store(cfg.db_path))[tid]] == ["programmer"]


def test_role_ls_lists_the_built_in_roles(old_project, capsys):
    assert cli.main(["get", "roles"]) == 0
    rows = [ln.split(None, 1) for ln in capsys.readouterr().out.splitlines()[1:]]
    built_in = {r[0] for r in rows if "built-in" in r[1]}
    assert built_in == {"builder", "uiux", "reviewer", "diffreview", "resolver", "architect"}
