"""The doctor's run warnings cover only the roles the project's current workflow can start (T-467)."""

import json

import pytest

from koi import friction_doctor
from koi.board import Board
from koi.store import Store
from koi.workflow import parse_workflow, preset
from workflows import planner_roles


def _bad_runs(cfg, tmp_path, role):
    """10 finished runs of `role`, each with 3 refused commands."""
    store = Store(cfg.db_path)
    for i in range(10):
        wd = tmp_path / f"{role}-{i}"
        (wd / "out").mkdir(parents=True)
        (wd / "out" / "stream.jsonl").write_text(json.dumps({"type": "result", "permission_denials": [{}] * 3}) + "\n")
        rid = store.add_run("T-1", role, "haiku")
        store.update_run(rid, status="finished", outcome="success", workdir=str(wd), num_turns=5)


def _warned(cfg):
    return [c.name.removeprefix("runs ") for c in friction_doctor.check_friction(cfg)]


@pytest.mark.parametrize("name,role,warns", [
    ("default", "planner", False),
    ("old roles", "planner", True),
    ("default", "builder", True),
    ("default", "uiux", True),  # a split part can be for uiux, in no stage's role list
    ("default", "resolver", True),  # runs outside stages
    ("default", "architect", True),  # the weekly review, in no stage's role list
    ("default", "programmer", False),  # the builder builds programmer parts
    ("default", "tester", False),
    ("old roles", "builder", True),
    ("old roles", "programmer", False),
])
def test_warns_only_for_roles_of_the_workflow(cfg, tmp_path, name, role, warns):
    cfg.workflow = planner_roles() if name == "old roles" else preset(name)
    _bad_runs(cfg, tmp_path, role)
    assert _warned(cfg) == ([role] if warns else [])


def test_resolver_runs_are_ignored_while_the_resolver_is_off(cfg, tmp_path):
    cfg.limits.conflict_resolver = False
    _bad_runs(cfg, tmp_path, "resolver")
    assert _warned(cfg) == []


def test_a_ticket_in_a_stage_nothing_leads_to_keeps_its_role(cfg, tmp_path):
    cfg.workflow = parse_workflow([{"id": "backlog", "roles": ["builder"], "on_pass": "done"},
                                   {"id": "testing", "roles": ["tester"]}, {"id": "done", "kind": "automatic"}])
    _bad_runs(cfg, tmp_path, "tester")
    board = Board(cfg.board_dir)
    ticket = board.create("left over", status="testing")
    assert _warned(cfg) == ["tester"]
    board.update(ticket.id, status="done")
    assert _warned(cfg) == []


def test_custom_role_warns_until_it_leaves_the_workflow(cfg, tmp_path):
    build = {"id": "in_progress", "roles": ["builder"]}
    end = {"id": "done", "kind": "automatic"}
    cfg.workflow = parse_workflow([build, {"id": "audit", "roles": ["auditor"]}, end])
    _bad_runs(cfg, tmp_path, "auditor")
    assert _warned(cfg) == ["auditor"]
    cfg.workflow = parse_workflow([build, end])
    assert _warned(cfg) == []
