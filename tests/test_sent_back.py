"""A ticket with work that comes back after an answer, a retry, a resume or a re-plan shows in Building (T-658)."""
import pytest

from koi import ops, sent_back
from koi.commands import get_cmd
from koi.views import notes, status, ticket, ticket_card
from koi.web import api_board
from koi.workflow import parse_workflow

from conftest import git, write_result
from engine_helpers import make_engine
from test_engine_builder import default_flow

ANSWER = "answer saved, the work so far is kept, the builder goes on with it"


def asking(commits: bool, question: bool = True):
    """A builder that does some work (or none), then asks a person (or fails)."""
    def script(role, spec):
        if commits:
            repo = spec.workdir / "repo"
            (repo / "half.py").write_text(f"# run {spec.run_id}\n")
            git("add", ".", cwd=repo)
            git("commit", "-q", "-m", f"{spec.ticket_id}: half", cwd=repo)
        write_result(spec, {"status": "needs_human", "human_only": True, "questions": ["pay?"]} if question
                     else {"status": "failed", "summary": "broke"})
    return script


def asked(cfg, commits=True, question=True, start="backlog"):
    e = make_engine(default_flow(cfg), asking(commits, question))
    t = e.board.create("Job", status=start)
    e.schedule()
    e.check_runs()
    return e, t.id


def test_answered_ticket_with_work_shows_in_building_and_runs_as_before(cfg):
    e, tid = asked(cfg)
    other = e.board.create("Fresh idea", status="backlog")
    assert ops.retry(e.board, tid, "no", workflow=cfg.workflow) == f"{tid}: {ANSWER}"
    t = e.board.get(tid)
    assert (t.status, t.origin) == ("backlog", "backlog")  # only what is shown differs
    assert (sent_back.shown_status(t), sent_back.note(t)) == ("in_progress", "answered, waits for an agent")
    assert [c.id for c, _ in e.candidates()] == [tid, other.id]
    e.board.update(other.id, status="paused")
    e.schedule()
    t = e.board.get(tid)
    assert (t.status, t.meta["started_from"]) == ("in_progress", "backlog")
    assert sent_back.MARK not in t.meta and not sent_back.note(t)


def test_no_note_while_the_next_run_of_a_building_ticket_works(cfg):
    e, tid = asked(cfg, start="in_progress")
    ops.retry(e.board, tid, "no", workflow=cfg.workflow)
    assert sent_back.note(e.board.get(tid)) == "answered, waits for an agent"
    e.schedule()
    assert [r["ticket_id"] for r in e.store.active_runs()] == [tid]
    t = e.board.get(tid)
    assert t.status == "in_progress" and not t.meta.get(sent_back.MARK)
    assert "waits for an agent" not in ticket_card.render(cfg, e.board, e.store, tid)
    assert "waits for an agent" not in ticket.render(cfg, e.board, e.store, tid)
    assert api_board.ticket_row(t, e.store, {}, wf=cfg.workflow)["back_note"] == ""
    assert "waits for an agent" not in get_cmd._ticket_rows([t], None)[0]["note"]


def test_ticket_without_commits_goes_back_to_ideas(cfg):
    e, tid = asked(cfg, commits=False)
    assert ops.retry(e.board, tid, "no", workflow=cfg.workflow) == f"{tid} moved to backlog"
    t = e.board.get(tid)
    assert (sent_back.shown_status(t), sent_back.note(t)) == ("backlog", "")


def test_named_stage_and_a_persons_own_move_are_shown_as_they_are(cfg):
    e, tid = asked(cfg)
    assert ops.retry(e.board, tid, to="backlog", workflow=cfg.workflow) == f"{tid} moved to backlog"
    assert sent_back.shown_status(e.board.get(tid)) == "backlog"
    ops.retry(e.board, tid, workflow=cfg.workflow)
    assert sent_back.note(e.board.get(tid)) == "sent back, waits for an agent"
    ops.set_status(e.board, tid, "backlog", "moved to backlog")
    assert sent_back.shown_status(e.board.get(tid)) == "backlog"


def test_pause_and_resume(cfg):
    e, tid = asked(cfg)
    ops.retry(e.board, tid, "no", workflow=cfg.workflow)
    ops.pause(e.store, e.board, tid)
    assert sent_back.shown_status(e.board.get(tid)) == "paused"
    said = ops.resume(e.store, e.board, tid, workflow=cfg.workflow)
    assert said == f"{tid} resumed: the work so far is kept, the builder goes on with it"
    t = e.board.get(tid)
    assert (t.status, sent_back.note(t)) == ("backlog", "resumed, waits for an agent")


def test_failed_run_stays_in_building(cfg):
    e, tid = asked(cfg, question=False)
    t = e.board.get(tid)
    assert (sent_back.shown_status(t), t.meta[sent_back.WORK]) == ("in_progress", True)


def test_replanned_ticket_shows_in_building(cfg):
    e, tid = asked(cfg, question=False)
    e._replan(e.board.get(tid), "stuck")
    t = e.board.get(tid)
    assert (t.status, sent_back.shown_status(t)) == ("backlog", "in_progress")


def test_question_koi_answers_itself_right_after_the_run_shows_in_building(cfg):
    def unsure(role, spec):
        asking(commits=True)(role, spec)
        write_result(spec, {"status": "needs_human", "questions": ["which one?"]})  # not only a person can answer

    e = make_engine(default_flow(cfg), unsure)
    tid = e.board.create("Job", status="backlog").id
    e.schedule()
    e.check_runs()
    t = e.board.get(tid)
    assert (t.status, sent_back.shown_status(t)) == ("backlog", "in_progress")


def test_workflow_without_building_keeps_the_ticket_where_it_goes(cfg):
    e, tid = asked(cfg)
    own = parse_workflow([{"id": "backlog", "kind": "agent", "roles": ["builder"], "on_pass": "done"},
                          {"id": "done", "kind": "automatic"}])
    assert ops.retry(e.board, tid, "no", workflow=own) == f"{tid} moved to backlog"
    assert sent_back.shown_status(e.board.get(tid)) == "backlog"


@pytest.mark.parametrize("wide", ["80", "140"])
def test_every_view_shows_building_and_the_note(cfg, monkeypatch, wide):
    monkeypatch.setenv("COLUMNS", wide)
    e, tid = asked(cfg)
    ops.retry(e.board, tid, "no", workflow=cfg.workflow)
    t = e.board.get(tid)
    note = notes.of(None, [t])[tid]
    assert note.text(True, wide=True).endswith("answered, waits for an agent")
    assert note.text(True).endswith("answered")
    rows = status.work(e.store, e.board, [], True)
    assert "building" in rows and "answered" in rows
    assert status.counts(e.board) == "open 1: building 1"
    card = ticket_card.render(cfg, e.board, e.store, tid)
    assert "answered, waits for an agent" in card and "> build" in card.replace("▸", ">")
    assert "in_progress (answered, waits for an agent)" in ticket.render(cfg, e.board, e.store, tid)
    row = api_board.ticket_row(t, e.store, {}, wf=cfg.workflow)
    assert (row["status"], row["column"], row["back_note"]) == ("backlog", "in_progress", "answered, waits for an agent")
    assert [r["note"] for r in get_cmd._ticket_rows([t], None)] == ["answered, waits for an agent"]
    assert sent_back.with_wait(t, "same file as T-9") == "answered, waits for an agent; same file as T-9"


def test_a_waiting_reason_says_more_than_the_note(cfg):
    e, tid = asked(cfg)
    ops.retry(e.board, tid, "no", workflow=cfg.workflow)
    snap = {"waiting": [{"code": "same_file", "entries": [{"id": tid, "reasons": [{"code": "same_file"}]}]}]}
    assert "answered" not in notes.of(snap, [e.board.get(tid)])[tid].text(True, wide=True)
    nxt = notes.of({"next": [{"id": tid, "rank": 2}]}, [e.board.get(tid)])[tid]
    assert (nxt.word, nxt.rank) == ("answered", 2)


def test_ticket_view_says_what_an_answer_does(cfg):
    e, tid = asked(cfg)
    info = api_board.blocked_info(e.board.get(tid), cfg.workflow)
    assert info["then"] == "Your answer goes to the agents as a note; the work so far is kept, the builder goes on with it."
