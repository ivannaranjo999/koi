"""Agents' human_actions: stored, notified once, shown in status/API, and a blocking one holds back `done`."""

import json
import sys

from koi import cli, human_actions, needs, ops
from koi.board import Board
from koi.engine import Engine
from koi.store import Store
from koi.web import common as common_mod, server

from conftest import FakeRunner, git, write_result
from test_engine import FixedBudget, run_until_quiet

ACTIONS = [
    {"what": "Add the API key", "why": "needed to deploy", "how": "edit .env", "blocking": True,
     "setting": {"scope": "project", "name": "x", "key": "k", "value": 1}},
    {"what": "Check the logo", "blocking": False},
    {"what": ""}, "junk", {"why": "no what"},
]


def agent(actions):
    def script(role, spec):
        repo = spec.workdir / "repo"
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "summary": "p"})
        elif role == "programmer":
            (repo / "f.py").write_text("x=1\n")
            git("add", ".", cwd=repo)
            git("commit", "-q", "-m", "f", cwd=repo)
            write_result(spec, {"status": "success", "summary": "b", "human_actions": actions})
        elif role == "reviewer":
            write_result(spec, {"status": "success", "verdict": "approve", "summary": "r"})
        else:
            write_result(spec, {"status": "success", "verdict": "pass", "summary": "t"})
    return script


def make(cfg, actions):
    cfg.proof.mode = "off"  # this agent leaves no proof; the gate has its own tests
    store = Store(cfg.db_path)
    sent = []
    e = Engine(cfg, runner=FakeRunner(agent(actions)), budget=FixedBudget(),
               notifier=lambda *a, **k: (sent.append((a, k)), store.event(k.get("kind", "notice"), a[0]))[0],
               store=store)
    return e, sent


def merge_branch(e, cfg, tid):
    branch = e.board.get(tid).meta["branch"]
    git("merge", "-q", "--no-ff", "-m", "merge", branch, cwd=cfg.repo)
    e.sync_remote(force=True)


def test_normalize_drops_malformed_and_never_raises():
    out = human_actions.normalize(ACTIONS, "programmer")
    assert [a["what"] for a in out] == ["Add the API key", "Check the logo"]
    assert out[0]["id"] == "A1" and out[0]["blocking"] is True and out[0]["status"] == "open"
    assert out[0]["setting"]["key"] == "k" and out[1]["blocking"] is False and out[1]["role"] == "programmer"
    assert human_actions.normalize("nope") == [] and human_actions.normalize(None) == []


def test_stored_notified_once_and_blocks_done(cfg, monkeypatch):
    e, sent = make(cfg, ACTIONS)
    t = e.board.create("Feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert len(t.human_actions) == 2
    notes = [a for a, k in sent if k.get("kind") == "human_action"]
    assert len(notes) == 2 and "Add the API key" in notes[0][0] and "edit .env" in notes[0][0]
    merge_branch(e, cfg, t.id)
    t = e.board.get(t.id)
    assert t.status == "needs_human" and t.meta["return_to"] == "done"
    assert "blocking human action open" in t.body
    run_until_quiet(e)
    assert len([1 for a, k in sent if k.get("kind") == "human_action"]) == 2  # not notified again
    text = ops.status_text(cfg, e.store, e.board, False)
    assert "Needs you (2):" in text and f"{t.id} A1 [blocks only this ticket] Add the API key" in text and "A2 [blocks nothing: optional] Check the logo" in text
    monkeypatch.setattr(server.config_mod, "projects", lambda: [cfg.name])
    monkeypatch.setattr(common_mod, "load_project", lambda n: cfg)
    assert server.actions_view()["actions"][0]["ticket"] == t.id
    # resolving the non-blocking one is not enough, the blocking one finishes it
    ops.resolve_human_action(e.board, t.id, "a2")
    assert e.board.get(t.id).status == "needs_human"
    ops.resolve_human_action(e.board, t.id, "A1")
    assert e.board.get(t.id).status == "done"
    assert not needs.items(cfg, e.store, e.board.tickets())


def test_non_blocking_action_does_not_hold_back_done(cfg):
    e, _ = make(cfg, [{"what": "Look at it"}])
    t = e.board.create("Feature")
    run_until_quiet(e)
    merge_branch(e, cfg, t.id)
    assert e.board.get(t.id).status == "done"
    assert "Look at it" in ops.status_text(cfg, e.store, e.board, False)


def test_old_tickets_load_and_cli_actions(cfg, capsys, monkeypatch):
    board = Board.for_config(cfg)
    t = board.create("Old")
    assert board.get(t.id).human_actions == []
    board.update(t.id, human_actions=human_actions.normalize([{"what": "Do X", "blocking": True}], "tester"))
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    assert cli.main(["actions"]) == 0
    assert "Do X" in capsys.readouterr().out
    assert cli.main(["actions", "resolve", t.id, "A1"]) == 0
    assert cli.main(["actions", "resolve", t.id, "A9"]) == 1
    assert board.get(t.id).human_actions[0]["status"] == "resolved"


# ---- T-230: near-duplicate open actions merge into one action with several roles

def ticket(actions=None):
    from types import SimpleNamespace
    for i, a in enumerate(actions or [], 1):
        a.setdefault("id", f"A{i}")
    return SimpleNamespace(id="T-1", meta={"human_actions": actions} if actions is not None else {})


def one(what, role, **kw):
    return {"what": what, "role": role, "roles": [role], "status": "open", "blocking": False, **kw}


VISUAL = {"uiux": "Visually check the login page on desktop and phone",
          "reviewer": "Check the login page: visually, on desktop & phone.",
          "tester": "Visual check of the login page on desktop and phone screenshots"}


def test_three_similar_actions_from_three_roles_make_one_open_action():
    t = ticket()
    for role, what in VISUAL.items():
        t.meta["human_actions"], added, merged = human_actions.merge(t, human_actions.normalize([{"what": what}], role))
        assert len(added) + len(merged) == 1
    acts = t.meta["human_actions"]
    assert len(acts) == 1 and acts[0]["id"] == "A1"
    assert acts[0]["roles"] == ["uiux", "reviewer", "tester"] and acts[0]["role"] == "uiux"
    assert acts[0]["what"] == VISUAL["uiux"]  # original text kept


def test_merge_reports_the_added_role_and_is_pure():
    before = [one("Add the API key", "programmer")]
    t = ticket(before)
    allv, added, merged = human_actions.merge(t, [{"what": "add the API key!", "role": "tester", "blocking": False}])
    assert added == [] and [(a["id"], r) for a, r in merged] == [("A1", "tester")]
    assert allv[0]["roles"] == ["programmer", "tester"]
    assert t.meta["human_actions"] == before  # the ticket itself is untouched
    assert before[0]["roles"] == ["programmer"]  # the merge did not mutate the stored dict


def test_same_role_again_changes_nothing():
    t = ticket([one("Check the logo", "tester")])
    allv, added, merged = human_actions.merge(t, [{"what": "Check the logo", "role": "tester"}])
    assert added == [] and merged == [] and allv[0]["roles"] == ["tester"]


def test_unrelated_actions_stay_separate():
    t = ticket([one("Add the API key", "programmer")])
    allv, added, merged = human_actions.merge(t, [{"what": "Check the logo", "role": "uiux"},
                                                  {"what": "Check the login page", "role": "uiux"}])
    assert [a["id"] for a in allv] == ["A1", "A2", "A3"]
    assert [a["what"] for a in added] == ["Check the logo", "Check the login page"] and merged == []


def test_similarity_threshold_is_jaccard_0_6():
    # {check, the, logo} vs {check, the, login, page}: 2 / 5 = 0.4, not the same action
    assert not human_actions.same_action({"what": "Check the logo"}, {"what": "Check the login page"})
    # {check, the, login, page} vs {check, the, login}: 3 / 4 = 0.75, the same action
    assert human_actions.same_action({"what": "Check the login page"}, {"what": "Check the login"})


def test_different_setting_is_not_merged():
    s = {"scope": "global", "key": "git.work_branch", "value": "koi/dev"}
    t = ticket([one("Set the work branch", "planner", setting=s)])
    allv, added, _ = human_actions.merge(t, [{"what": "Set the work branch", "role": "tester"}])
    assert len(allv) == 2 and added[0]["id"] == "A2"
    allv, added, _ = human_actions.merge(t, [{"what": "Set the work branch", "role": "tester", "setting": dict(s)}])
    assert len(allv) == 1 and added == []  # equal settings do match


def test_resolved_action_is_not_merged_and_a_new_one_is_added():
    t = ticket([one("Check the logo", "uiux", status="resolved")])
    allv, added, merged = human_actions.merge(t, [{"what": "Check the logo", "role": "tester"}])
    assert [a["id"] for a in allv] == ["A1", "A2"] and allv[0]["status"] == "resolved"
    assert added[0]["id"] == "A2" and merged == []


def test_blocking_is_ored_and_text_kept():
    t = ticket([one("Check the logo", "uiux")])
    allv, _, merged = human_actions.merge(t, [{"what": "Check the logo!", "role": "tester", "blocking": True}])
    assert allv[0]["blocking"] is True and merged == [(allv[0], "tester")]
    assert human_actions.blocking_open(ticket(allv)) == [allv[0]]
    allv, _, merged = human_actions.merge(ticket(allv), [{"what": "Check the logo", "role": "reviewer",
                                                          "blocking": False}])
    assert allv[0]["blocking"] is True and merged[0][1] == "reviewer"


def test_old_tickets_without_roles_load_and_merge():
    old = [{"id": "A1", "what": "Do X", "why": "", "how": "", "blocking": True, "role": "tester", "status": "open"}]
    t = ticket(old)
    assert human_actions.open_actions(t) == old
    assert human_actions.describe(old[0]) == "A1 [blocking] Do X (tester)"
    allv, added, merged = human_actions.merge(t, [{"what": "Do X", "role": "uiux"}])
    assert allv[0]["roles"] == ["tester", "uiux"] and allv[0]["role"] == "tester" and added == []
    assert "roles" not in old[0]  # the old dict is not mutated


def test_engine_logs_merged_roles_without_a_new_notification_or_id(cfg):
    e, sent = make(cfg, [])
    t = e.board.create("Feature")
    for role, what in VISUAL.items():
        e._record_human_actions(e.board.get(t.id), role, {"human_actions": [{"what": what}]})
    t = e.board.get(t.id)
    assert [a["id"] for a in t.human_actions] == ["A1"] and t.human_actions[0]["roles"] == [
        "uiux", "reviewer", "tester"]
    assert len([1 for _, k in sent if k.get("kind") == "human_action"]) == 1
    assert "A1 also needed by reviewer" in t.body and "A1 also needed by tester" in t.body
    assert "Visually check" in ops.status_text(cfg, e.store, e.board, False)
