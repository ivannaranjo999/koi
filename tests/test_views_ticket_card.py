"""T-488: `koi show T-x` is a short card in every stage; `--full` keeps every block of the long view."""
import json
import os
import re

import pytest

from koi import activities, cli, config as config_mod, glance, paths, projects, queue, textfmt, workflow
from koi.board import Board
from koi.store import Store
from koi.views import ticket_card
from workflows import planner_roles


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: os.getpid())
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    cfg = config_mod.load("demo")
    return cfg, Board.for_config(cfg), Store(cfg.db_path)


def hold(store, tid, code, text="held", clears="", tickets=None, **data):
    """Save a snapshot where one reason, built the way the engine builds it, holds a ticket."""
    r = queue.Reason(code, text, [tid] if tickets is None else tickets, clears_when=clears, data=data).to_dict()
    store.set("queue", json.dumps({"ts": "2026-12-24T09:00:00+00:00", "now": {}, "waiting": [
        {"code": code, "entries": [{"id": tid, "reasons": [r]}]}]}))


def works(store, tid, role, ai=True):
    """The saved queue lists a run or a background job of the ticket, as the engine writes it."""
    row = activities.row(f"x:{tid}", role, tid, ai=ai, model="opus")
    store.set("queue", json.dumps(queue.with_running(queue.load(store) or {"now": {}}, {}, [row])))


def card(proj, tid, width=80, alive=True, monkeypatch=None):
    out = ticket_card.render(*proj, tid, alive=alive)
    lines = out.splitlines()
    assert len(lines) <= 12, out
    assert not [ln for ln in lines if len(ln) > ticket_card.width() or ln != ln.rstrip()], out
    assert lines[-1].startswith(f"all of it: koi show {tid} --full")
    return out


@pytest.fixture(params=[80, 120])
def narrow(request, monkeypatch):
    monkeypatch.setattr(ticket_card, "width", lambda: request.param)
    return request.param


@pytest.mark.parametrize("status, stage, row", [
    ("backlog", "> plan   build", "no reason yet"), ("planned", "+ plan   > build", "no reason yet"),
    ("in_progress", "+ plan   > build", "no reason yet"), ("review", "+ build   > review   merge", "no reason yet"),
    ("ready_to_merge", "+ review   > merge", "no reason yet"),
    ("done", "+ merge", "+ done"), ("dropped", "plan   build   review   merge", "= dropped"),
    ("split", "+ plan   > build", "split, no parts found"), ("paused", "+ plan   > build", "= paused"),
    ("needs_human", "+ plan   > build", "! you: answer")])
def test_card_in_every_status_without_runs_or_snapshot(proj, narrow, status, stage, row):
    cfg, board, store = proj
    t = board.create("A long title " * 12, "", status=status)
    out = card(proj, t.id)
    assert stage in out and row in out and "0 runs" in out
    assert ("P3 feature, normal risk" in out) == (narrow == 120)


@pytest.mark.parametrize("status", ["needs_human", "paused"])
def test_a_held_ticket_keeps_its_stage(proj, status):
    t = proj[1].create("x", "", status=status)
    proj[1].update(t.id, return_to="review")
    assert "+ build   > review   merge" in card(proj, t.id)
    proj[1].update(t.id, return_to="done")  # merged already, only the person's part is open
    assert "+ plan   + build   + review   + merge" in card(proj, t.id)


def test_a_test_step_of_an_own_workflow(proj):
    t = proj[1].create("x", status="testing")
    own = workflow.parse_workflow([{"id": "in_progress", "roles": ["builder"]}, {"id": "testing", "roles": ["my-tester"]},
                                   {"id": "ready_to_merge", "kind": "human"}, {"id": "done", "kind": "automatic"}])
    assert "> test   merge" in ticket_card.stage_line(t, own, 80, False)


def test_custom_workflow(proj, narrow):
    cfg, board, store = proj
    cfg.workflow = workflow.Workflow([workflow.Stage(f"s{i}", f"Custom stage {i}", on_pass=f"s{i + 1}") for i in range(12)]
                                     + [workflow.Stage("s12", "Last", on_pass="done"), workflow.Stage("done", kind="automatic")])
    board = Board.for_config(cfg)
    for status, want in (("s0", "> Custom stage 0"), ("s6", "> Custom stage 6"), ("s12", "> Last")):
        t = board.create("x", "", status=status)
        out = card((cfg, board, store), t.id)
        assert want in out and "..." in out.splitlines()[2]
    t.meta["status"] = "gone"  # a stage that was removed from the workflow
    assert "> gone" in ticket_card.stage_line(t, cfg.workflow, 80, False)


def test_split_counts_its_parts(proj):
    t = proj[1].create("x", "", status="split")
    proj[1].create("a", "", status="done", parent=t.id)
    proj[1].create("b", "", status="planned", parent=t.id)
    assert "its parts, 1 of 2 done" in card(proj, t.id)


def test_waits_for_another_ticket_names_what_it_does(proj, narrow):
    cfg, board, store = proj
    a, b = board.create("The first one", "", status="review"), board.create("x", "", status="planned")
    store.add_run(a.id, "reviewer", "opus")
    hold(store, b.id, "depends_on", f"waits for {a.id}", f"when {a.id} is done", deps=[a.id])
    works(store, a.id, "reviewer")
    out = card(proj, b.id)
    assert "(review > running)" in out and f"starts by itself when {a.id} is done" in out
    assert ("The first one" in out) == (narrow == 120)
    out = card(proj, a.id)
    assert "now      > running reviewer" in out and "1 run\n" in out
    assert "next     koi up -d" in card(proj, a.id, alive=False)


def test_what_runs_comes_only_from_the_queue_snapshot(proj):
    cfg, board, store = proj
    t = board.create("x", "", status="ready_to_merge")
    store.add_run(t.id, "reviewer", "opus")
    assert "running" not in card(proj, t.id)  # not in the saved list: the CLI has no second opinion
    works(store, t.id, "merge", ai=False)
    assert "now      > merging, no AI" in card(proj, t.id)
    assert "waits    = koi is stopped" in card(proj, t.id, alive=False)  # work without AI ends with koi


@pytest.mark.parametrize("code", list(queue.CODES))
def test_every_wait_code_gives_a_word_and_a_next_step(proj, code):
    t = proj[1].create("x", "", status="review")
    hold(proj[2], t.id, code, clears="the next attempt")
    out = card(proj, t.id)
    assert "next     " in out
    if code != "approval":  # no open gate: the OK was given
        assert glance.word(code) in out


def test_you_paused_koi_and_koi_is_stopped(proj):
    cfg, board, store = proj
    t = board.create("x", "", status="planned")
    store.set("paused", "1")
    hold(store, t.id, "paused", tickets=[])
    assert "next     koi resume\n" in card(proj, t.id)
    assert "koi is stopped" in card(proj, t.id, alive=False) and "next     koi up -d" in card(proj, t.id, alive=False)


def test_old_reasons_are_not_shown_after_the_ticket_moved(proj):
    t = proj[1].create("x", "", status="planned")
    hold(proj[2], t.id, "status:needs_human")
    assert "no reason yet" in card(proj, t.id)


def test_what_a_person_does_is_a_whole_command(proj, narrow):
    cfg, board, store = proj
    t = board.create("x", "", status="needs_human")
    board.update(t.id, log=f"needs human: ticket budget of ${cfg.billing.per_ticket_usd:.2f} used up")
    out = card(proj, t.id)
    assert re.search(r"next     koi config set billing.per_ticket_usd \d+ && koi retry " + t.id, out)
    assert "! you" in out


def test_proof_word_only_when_it_is_missing_or_broken(proj):
    cfg, board, store = proj
    t = board.create("x", "", status="review")
    assert "proof" not in card(proj, t.id)
    store.decision("proof", "missing", "no proof and no reason", t.id)
    assert "proof    x missing" in card(proj, t.id)
    store.decision("proof", "attached", "1 proof file(s)", t.id)
    assert "proof" not in card(proj, t.id)
    board.update(t.id, proof=1)
    assert "proof    x broken" in card(proj, t.id)  # the ticket counts a file, the folder is gone
    dest = paths.proofs_dir(cfg.name) / t.id
    dest.mkdir(parents=True)
    (dest / "proof.json").write_text(json.dumps({"runs": [{"run": 1, "role": "builder", "files": [{"name": "a.txt"}]}]}))
    assert "proof    x broken" in card(proj, t.id)
    (dest / "r1-a.txt").write_text("ok")
    assert "proof" not in card(proj, t.id)


HEADINGS = ("ID: ", "Status: ", "Cost: ", "## Goal", "DECISIONS (newest first", "RUNS\n", "LATEST HANDOFF (", "No proof: ")


def test_full_has_every_block_and_n_implies_it(proj, capsys):
    cfg, board, store = proj
    t = board.create("x", "## Goal\nDo it\n", status="review")
    store.add_run(t.id, "programmer", "sonnet")
    store.decision("start", "go", "word " * 30 + "END", t.id)
    board.update(t.id, no_proof_reason="docs only, nothing to run")
    (board.handoffs_dir / t.id).mkdir()
    (board.handoffs_dir / t.id / "01-programmer.md").write_text("handoff text")
    outs = []
    for argv in (["--full"], ["-n", "5"]):
        assert cli.main(["show", t.id, *argv]) == 0
        outs.append(capsys.readouterr().out)
    assert outs[0] == outs[1]
    assert not [h for h in HEADINGS if h not in outs[0]], outs[0]
    decisions = outs[0].split("DECISIONS")[1].split("RUNS\n")[0].splitlines()[1:]
    assert "END" in outs[0] and max(map(len, decisions)) <= textfmt.width()  # wrapped, not cut
    assert cli.main(["show", t.id]) == 0 and "DECISIONS" not in capsys.readouterr().out
    assert cli.main(["show", "T-999"]) == 1
