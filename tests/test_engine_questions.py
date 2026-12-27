"""Planner questions in the engine (T-407): go and wait, assumptions, answers before and after the merge."""

import pytest

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from koi import answers, ops, questions
from koi.web.api_board import blocked_info
from workflows import old_roles


@pytest.fixture(autouse=True)
def old_workflow(cfg):
    """Only the planner asks questions of this kind."""
    cfg.workflow = old_roles()

GO = {"text": "Keep the old format?", "default": "yes", "kind": "go", "yes_no": True}
WAIT = {"text": "Delete the old data?", "default": "no", "kind": "wait"}


def _agent(*results, only=None):
    """The planner returns `results` in turn (then plain success); other roles are happy."""
    left = list(results)

    def agent(role, spec):
        if role == "planner" and left and only in (None, spec.ticket_id):
            write_result(spec, left.pop(0), "# plan\nstep 1\n")
        else:
            happy_agent(role, spec)
    return agent


def _ok(*qs, **extra):
    return {"status": "success", "next_role": "programmer", "summary": "plan", "questions": list(qs), **extra}


def _asks(*qs, **extra):
    return {"status": "needs_human", "summary": "?", "questions": list(qs), **extra}


def _choices(e, tid, kind="questions"):
    return [d["choice"] for d in e.store.decisions(tid) if d["kind"] == kind][::-1]


def _engine(cfg, *results, **kw):
    e = make_engine(cfg, _agent(*results, **kw))
    e.pushed = []
    log = e.notify

    def notify(msg, tid=None, kind="notice", push=True, short=""):
        if push and kind == "needs_human":
            e.pushed.append(msg)
        log(msg)
    e.notify = notify
    return e


def _planner_runs(e, tid):
    return sum(r["role"] == "planner" for r in e.store.runs(tid))


def _handoff(e, tid):
    return next(h.read_text() for h in reversed(e.board.handoffs(tid)) if "Answers from the human" in h.read_text())


def test_go_question_plans_and_records_assumptions(cfg):
    e = _engine(cfg, _ok(GO, assumptions=["Only Linux matters"],
                         interview=[{"q": "Where?", "a": "in x.py", "basis": "found", "evidence": "x.py:3"}]))
    t = e.board.create("Export")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge" and e.pushed == []
    assert [(q["id"], q["kind"], q["status"]) for q in t.meta["questions"]] == [("Q1", "go", "open")]
    body = t.body
    assert "## Assumptions\n- Q1 (assumed): Keep the old format? -> yes\n- Only Linux matters" in body
    assert "## Decisions\n- Where? -> in x.py (found: x.py:3)" in body
    assert body.index("## Assumptions") < body.index("## Log")
    d = next(d for d in e.store.decisions(t.id) if d["kind"] == "questions")
    assert d["choice"] == "go"


def test_no_questions_is_recorded_and_leaves_the_ticket_alone(cfg):
    e = _engine(cfg)
    t = e.board.create("Plain")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert _choices(e, t.id) == ["none"]
    assert "questions" not in t.meta and "## Assumptions" not in t.body


def test_a_new_planner_run_drops_the_old_assumptions_and_decisions(cfg):
    e = _engine(cfg, _ok(assumptions=["Only Linux matters"], interview=[{"q": "Where?", "a": "in x.py"}]), _ok())
    t = e.board.create("Export")
    run_until_quiet(e)
    assert "- Only Linux matters" in e.board.get(t.id).body and "- Where? -> in x.py" in e.board.get(t.id).body
    e.board.update(t.id, status="backlog")
    run_until_quiet(e)
    body = e.board.get(t.id).body
    assert _planner_runs(e, t.id) == 2
    assert "Only Linux matters" not in body and "Where?" not in body
    assert "## Assumptions\nNone.\n" in body and "## Decisions\nNone.\n" in body


def test_sections_a_human_wrote_stay_when_the_planner_gives_none(cfg):
    e = _engine(cfg, _ok(), _ok())
    t = e.board.create("Export", "## Goal\nx\n\n## Decisions\nUse CSV.\n")
    run_until_quiet(e)
    e.board.update(t.id, status="backlog")
    run_until_quiet(e)
    assert _planner_runs(e, t.id) == 2 and "## Decisions\nUse CSV.\n" in e.board.get(t.id).body


@pytest.mark.parametrize("text", ["no", "yes"])
def test_a_go_answer_does_not_end_the_wait_for_another_reason(cfg, text):
    e = _engine(cfg)
    t = e.board.create("Export")
    e.board.update(t.id, status="in_progress", questions=questions.answer(questions.normalize([GO]), "Q1", text))
    e._needs_human(e.board.get(t.id), "programmer has questions: may I rotate the key?")
    before = e.board.get(t.id)
    run_until_quiet(e, 3)
    t = e.board.get(t.id)
    assert t.status == "needs_human" and t.body == before.body and t.meta == before.meta
    assert not t.meta["questions"][0]["handled"] and _planner_runs(e, t.id) == 0
    e.board.update(t.id, status="planned")  # the human dealt with it: the answer counts now
    e._process_answers()
    t = e.board.get(t.id)
    assert t.meta["questions"][0]["handled"]
    assert t.status == ("backlog" if text == "no" else "planned")


@pytest.mark.parametrize("status", ["needs_human", "success"])
def test_wait_question_holds_only_its_ticket(cfg, status):
    e = _engine(cfg, {**_asks(WAIT, GO), "status": status}, only="T-1")
    t, other = e.board.create("Risky"), e.board.create("Other")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "needs_human"
    assert blocked_info(t)["reason"] == "planner has questions: Delete the old data?"
    assert blocked_info(t)["questions"] == ["Delete the old data?"]
    assert e.board.get(other.id).status == "ready_to_merge"
    assert len(e.pushed) == 1
    assert _choices(e, t.id) == ["wait"]


def test_never_wait_goes_on_with_the_defaults(cfg):
    cfg.planner.questions = "never_wait"
    e = _engine(cfg, _asks(WAIT))
    t = e.board.create("Risky")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge" and e.pushed == [] and t.meta["replans"] == 1
    assert _choices(e, t.id) == ["go", "none"]


def test_a_planner_that_keeps_stopping_is_held_with_a_clear_reason(cfg):
    cfg.planner.questions = "never_wait"
    cfg.limits.max_replans = 1
    e = _engine(cfg, _asks(WAIT), _asks(WAIT))
    t = e.board.create("Risky")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "needs_human" and len(e.pushed) == 1
    assert "the planner stopped, but none of its questions has to wait" in e.pushed[0]
    assert "already re-planned 1x" in e.pushed[0]


def test_always_wait_holds_on_a_go_question(cfg):
    cfg.planner.questions = "always_wait"
    e = _engine(cfg, _ok(GO))
    t = e.board.create("Export")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "needs_human"


@pytest.mark.parametrize("raw", ["blue or green?", {"text": "blue or green?", "default": "blue"}])
def test_needs_human_without_a_kind_waits(cfg, raw):
    e = _engine(cfg, _asks(raw, human_only=True))
    t = e.board.create("Colour")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "needs_human" and "needs human: planner has questions: blue or green?" in t.body


def test_needs_human_without_questions_is_as_before(cfg):
    e = _engine(cfg, _asks())
    t = e.board.create("Colour")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "needs_human" and "planner needs a decision" in t.body


def test_all_wait_answers_send_the_ticket_back_to_planning(cfg):
    e = _engine(cfg, _asks(WAIT, {**WAIT, "text": "Rename the API?"}))
    t = e.board.create("Risky")
    run_until_quiet(e, 4)
    answers.answer_question(e.board, t.id, "Q1", "yes")
    run_until_quiet(e, 2)
    assert e.board.get(t.id).status == "needs_human"  # one is still open
    answers.answer_question(e.board, t.id, "Q2")
    e._process_answers()
    t = e.board.get(t.id)
    assert t.status == "backlog" and t.meta["return_to"] is None and not t.meta.get("replans")
    assert all(q["handled"] for q in t.meta["questions"])
    text = _handoff(e, t.id)
    assert "Q1: Delete the old data? -> yes (your default was: no)" in text and "Q2: Rename the API? -> no" in text
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert "Q1 (answered): Delete the old data? -> yes" in e.board.get(t.id).body


def test_asking_again_does_not_notify_twice_or_repeat_an_answer(cfg):
    e = _engine(cfg, _asks(WAIT), _asks(WAIT), _asks(WAIT, {**WAIT, "text": "Rename the API?"}))
    t = e.board.create("Risky")
    run_until_quiet(e, 4)
    e.board.update(t.id, status="backlog")  # `koi move`
    run_until_quiet(e, 4)
    assert e.board.get(t.id).status == "needs_human" and len(e.pushed) == 1
    answers.answer_question(e.board, t.id, "Q1", "yes")
    run_until_quiet(e, 4)
    t = e.board.get(t.id)
    assert [(q["id"], q["status"]) for q in t.meta["questions"]] == [("Q1", "answered"), ("Q2", "open")]
    assert len(e.pushed) == 2  # a new question


def test_the_notice_says_how_to_answer_and_the_note_reaches_the_planner(cfg):
    seen = []

    def agent(role, spec):
        if role != "planner":
            return happy_agent(role, spec)
        ticket = (spec.workdir / "ctx" / "ticket.md").read_text()
        seen.append("human note: yes, delete it" in ticket)
        write_result(spec, _ok() if seen[-1] else _asks(WAIT), "# plan\n")
    e = _engine(cfg)
    e.runner.script = agent
    t = e.board.create("Risky")
    run_until_quiet(e, 4)
    assert f'koi retry {t.id} --note "your answer"' in e.pushed[0]
    ops.retry(e.board, t.id, workflow=cfg.workflow)  # no note: planned again, never built on the open question
    assert e.board.get(t.id).status == "backlog"
    run_until_quiet(e, 4)
    assert e.board.get(t.id).status == "needs_human" and len(seen) == 2
    ops.retry(e.board, t.id, note="yes, delete it", workflow=cfg.workflow)
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge" and len(seen) == 3 and not questions.waiting(t)


def test_a_planner_that_needs_a_decision_gets_the_answer_as_a_note(cfg):
    e = _engine(cfg, _asks())
    t = e.board.create("Colour")
    run_until_quiet(e)
    assert f'→ koi retry {t.id} --note "your answer" | koi show {t.id}' in e.pushed[0]


@pytest.mark.parametrize("mode,question,blamed", [("never_wait", WAIT, False), ("auto", GO, True)])
def test_going_on_with_the_defaults_blames_the_planner_only_for_its_own_mistake(cfg, mode, question, blamed):
    cfg.planner.questions = mode
    e = _engine(cfg, _asks(question))
    judged = []
    e._judge = lambda tid, role, q: judged.append((role, q))
    e.board.create("Risky")
    run_until_quiet(e, 3)
    assert (("planner", 0) in judged) == blamed


def test_late_different_answer_before_the_merge_replans(cfg):
    e = _engine(cfg, _ok(GO))
    t = e.board.create("Export")
    run_until_quiet(e)
    answers.answer_question(e.board, t.id, "Q1", "no")
    e._process_answers()
    t = e.board.get(t.id)
    assert t.status == "backlog" and t.meta["branch"]
    assert not t.meta.get("replans") and not t.meta.get("min_tiers")  # nobody failed
    assert "Q1: Keep the old format? -> no (your default was: yes)" in _handoff(e, t.id)
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge" and _planner_runs(e, t.id) == 2
    assert _choices(e, t.id, "answer") == ["replan"]


@pytest.mark.parametrize("fields", [{"status": "done"}, {"status": "split"},
                                    {"status": "needs_human", "return_to": "done"}])
def test_late_different_answer_after_landing_files_one_follow_up(cfg, fields):
    e = _engine(cfg)
    t = e.board.create("Export", priority=2, requested_by="ada")
    qs = questions.answer(questions.normalize([GO]), "Q1", "no")
    e.board.update(t.id, questions=qs, **fields)
    e._process_answers()
    e._process_answers()
    new = [x for x in e.board.tickets() if x.id != t.id]
    assert len(new) == 1 and new[0].title == f"Follow up {t.id}: Keep the old format?"
    assert new[0].priority == 2 and new[0].requested_by == "ada" and new[0].kind == "feature"
    assert new[0].status == "backlog" and "- Answer: no" in new[0].body
    assert e.board.get(t.id).status == fields["status"] and f"follow-up {new[0].id}" in e.board.get(t.id).body


def test_late_same_answer_changes_nothing(cfg):
    e = _engine(cfg, _ok(GO))
    t = e.board.create("Export")
    run_until_quiet(e)
    answers.answer_question(e.board, t.id, "Q1", "Yes")
    run_until_quiet(e, 3)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge" and _planner_runs(e, t.id) == 1
    assert t.body.count("Q1 confirmed") == 1 and len(e.board.tickets()) == 1


def test_an_answer_waits_for_a_running_agent_a_merge_and_a_pause(cfg, monkeypatch):
    e = _engine(cfg)
    t = e.board.create("Export")
    e.board.update(t.id, status="ready_to_merge", questions=questions.answer(questions.normalize([GO]), "Q1", "no"))

    def status():
        e._process_answers()
        return e.board.get(t.id).status

    with monkeypatch.context() as m:
        m.setattr(e.store, "active_runs", lambda: [{"ticket_id": t.id}])
        assert status() == "ready_to_merge"
    e._merges["T-99"] = {"members": ["T-99", t.id]}
    assert status() == "ready_to_merge"
    e._merges.clear()
    e._landing = t.id
    assert status() == "ready_to_merge"
    e._landing = None
    e.board.update(t.id, status="paused")
    assert status() == "paused"
    e.board.update(t.id, status="ready_to_merge")
    assert status() == "backlog"


def test_one_bad_ticket_does_not_stop_the_others(cfg, monkeypatch):
    e = _engine(cfg)
    qs = questions.answer(questions.normalize([GO]), "Q1", "no")
    bad, good = e.board.create("Bad"), e.board.create("Good")
    for t in (bad, good):
        e.board.update(t.id, status="planned", questions=qs)
    real = e.board.add_handoff
    monkeypatch.setattr(e.board, "add_handoff",
                        lambda tid, *a: (_ for _ in ()).throw(OSError("disk")) if tid == bad.id else real(tid, *a))
    e._process_answers()
    e._process_answers()
    assert e.board.get(good.id).status == "backlog" and e.board.get(bad.id).status == "planned"
    assert len(e.store.events_of_kind("answers_error")) == 1  # not one per tick
