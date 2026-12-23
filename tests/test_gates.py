"""Approve stages: workflow fields, validation, and the gate on the board (T-464)."""

import json

import pytest

from koi import cli, gates, settings as settings_mod, workflow as w
from koi.board import Board
from koi.mcp_assign_cli import _materialize
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)


def flow(**stage):
    """in_progress → ok (approve) → done; `stage` changes the approve stage."""
    return [{"id": "in_progress", "roles": ["programmer"]}, {"id": "ok", "kind": "approve", **stage},
            {"id": "done", "kind": "automatic"}]


def test_design_is_lean_with_your_ok_before_the_merge():
    lean, design = w.preset("lean"), w.preset("design")
    assert w.validate(design) == [] and design.name == "design"
    st = design.get("approve")
    assert (st.title, st.kind, st.when, st.on_pass, st.on_fail) == (
        "Your OK", "approve", "design", "ready_to_merge", "in_progress")
    assert design.get("review").on_pass == "approve"
    assert [i for i in design.ids if i != "approve"] == lean.ids
    assert all(s.kind != "approve" for n in w.PRESETS if n != "design" for s in w.preset(n).stages)
    assert w.lane_label("approve", design) == "Your OK"


def test_defaults_of_an_approve_stage():
    wf = w.parse_workflow(flow(checklist=[" a  phone ", "Telegram"]))
    st = wf.get("ok")
    assert w.validate(wf) == []
    assert (st.when, st.on_fail, st.checklist) == ("all", "in_progress", ["a phone", "Telegram"])
    assert w.parse_workflow(flow(checklist=[])).get("ok").checklist is None
    assert w.parse_workflow([{"id": "x", "kind": "human"}]).get("x").on_fail == "needs_human"


@pytest.mark.parametrize("extra, message", [
    ({"roles": ["reviewer"]}, "cannot have roles"),
    ({"tool": "codex"}, "cannot have tool"),
    ({"command": "true"}, "cannot have command"),
    ({"mcp": ["github"]}, "cannot have mcp"),
    ({"skills": ["x"]}, "cannot have skills"),
    ({"when": "sometimes"}, "unknown when 'sometimes' (use all, design)"),
    ({"on_fail": "needs_human"}, "on_fail must be a stage with a coding role"),
    ({"on_fail": "done"}, "on_fail must be a stage with a coding role"),
])
def test_wrong_fields_are_readable_errors(extra, message):
    errs = w.validate(w.parse_workflow(flow(**extra)))
    assert any(message in e and "'ok'" in e for e in errs), errs


@pytest.mark.parametrize("key, value", [("when", "all"), ("checklist", ["a"])])
def test_the_new_fields_belong_to_approve_only(key, value):
    raw = flow()
    raw[0][key] = value
    assert w.validate(w.parse_workflow(raw)) == [f"stage 'in_progress': {key} is only used with kind approve"]


@pytest.mark.parametrize("value", ["a phone", [1], [""]])
def test_checklist_must_be_texts(value):
    with pytest.raises(ValueError, match="stage ok: checklist must be a list of texts"):
        w.parse_workflow(flow(checklist=value))


def test_the_merge_stage_cannot_be_a_gate():
    # the engine merges tickets in ready_to_merge by its id, so a gate there would never hold anything
    raw = flow()
    raw[1]["id"] = "ready_to_merge"
    assert any("koi uses this id itself" in e for e in w.validate(w.parse_workflow(raw)))


def test_workflow_show_and_preset_written_out_keep_the_fields():
    text = cli._workflow_table(w.parse_workflow(flow(when="design", checklist=["Real phone"])))
    assert "ok asks for your OK on design tickets (when: design); checklist:\n  - Real phone" in text
    assert "asks for your OK" not in cli._workflow_table(w.preset("lean"))
    again = w.parse_workflow(_materialize(w.preset("design"), "design"))
    assert w.validate(again) == [] and again.get("approve") == w.preset("design").get("approve")


def test_dashboard_save_keeps_the_fields(web):  # noqa: F811
    url = "/api/projects/webby/workflow"
    assert call(web + url, {"preset": "design"})[0] == 200
    d = json.loads(call(web + url)[1])
    st = next(s for s in d["stages"] if s["id"] == "approve")
    assert (st["kind"], st["label"], st["when"], d["whens"]) == ("approve", "Your OK", "design", ["all", "design"])
    st["checklist"] = ["Real phone"]
    status, text = call(web + url, {"stages": d["stages"]})
    assert status == 200, text
    _, raw = settings_mod.read_path("project", "webby", ["workflow"])
    saved = next(s for s in raw if s["id"] == "approve")
    assert (saved["when"], saved["checklist"]) == ("design", ["Real phone"])
    assert not any("when" in s or "checklist" in s for s in raw if s["id"] != "approve")


# ------------------------------------------------------------------ the gate on the board
@pytest.fixture
def waiting(tmp_path):
    board = Board(tmp_path / "board", stages=["approve"])
    t = board.create("Card", status="approve")
    return board, board.update(t.id, gate=gates.new_gate(None, "approve", ["Real phone"], 7, "2026-12-23T10:00:00+00:00"))


def test_approve_only_writes_the_gate(waiting):
    board, t = waiting
    assert gates.approve(board, t.id, "g1") == "T-001: G1 approved"
    now = board.get(t.id)
    assert (now.status, now.meta["gate"]["state"], now.meta["gate"]["run"]) == ("approve", "approved", 7)
    assert "human: G1 approved" in now.body
    with pytest.raises(ValueError, match="G1 is already approved"):
        gates.answer(board, t.id, "too late")


def test_answer_keeps_the_text(waiting):
    board, t = waiting
    with pytest.raises(ValueError, match="say what to change"):
        gates.answer(board, t.id, "  \n")
    gates.answer(board, t.id, "Bigger button\nand less red ", "G1")
    now = board.get(t.id)
    assert (now.status, now.meta["gate"]["state"]) == ("approve", "answered")
    assert now.meta["gate"]["text"] == "Bigger button\nand less red"
    with pytest.raises(ValueError, match="already answered"):
        gates.approve(board, t.id)


def test_an_old_or_wrong_question_is_never_answered(waiting):
    board, t = waiting
    board.update(t.id, gate=gates.new_gate(t.meta["gate"], "approve", [], 8, "x"))
    with pytest.raises(ValueError, match="no open gate G1: it waits for your OK on G2"):
        gates.approve(board, t.id, "G1")
    board.update(t.id, status="in_progress")  # moved by hand; the engine has not seen it yet
    assert gates.open_gate(board.get(t.id)) is None
    with pytest.raises(ValueError, match="G2 is already closed"):
        gates.approve(board, t.id)
    other = board.create("No gate")
    with pytest.raises(ValueError, match="does not wait for your OK"):
        gates.approve(board, other.id)


def test_question_and_description_have_the_commands(waiting):
    _, t = waiting
    text = gates.question(t, t.meta["gate"])
    assert "“Card” waits for your OK (G1)\n☐ Real phone\n" in text
    for cmd in ("koi todo done T-001 G1", 'koi todo answer T-001 G1 "what to change"'):
        assert cmd in text and cmd in gates.describe(t)
