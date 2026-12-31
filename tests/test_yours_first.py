"""T-646: while usage is ahead of its pace the person's tickets go first and the ones koi filed itself wait."""

import json

import pytest

from koi import autoideas, glance, limit_reasons, ops, paths, projects, queue, yours_first
from koi.budget import ApiBudget, Gate
from koi.supervisor import Supervisor
from koi.views import why

from engine_helpers import FixedBudget, happy_agent, make_engine
from test_pacing import Clock
from test_supervisor_web import home, make_repo, supervisor  # noqa: F401  (home is a fixture)

ME = "Ann <ann@example.com>"


class Paced(FixedBudget):
    """A subscription gate whose `paced` windows are ahead of their pace."""

    def __init__(self, allowed=1, *paced):
        super().__init__(allowed)
        self.paced = paced

    def gate(self, fresh=False):
        kind = f"{self.paced[0]}_pace" if self.paced else "full"
        return Gate(self.allowed, "test", kind=kind, cause=kind, message="Slowed", window=(self.paced or ("",))[0], paced=self.paced)


def engine(cfg, *paced, allowed=1):
    cfg.billing.max_parallel = 3
    cfg.roles["builder"].max_parallel = 3
    return make_engine(cfg, happy_agent, Paced(allowed, *paced))


def chore(e, title="Stabilize flaky tests", **meta):
    meta = {"status": "planned", "role": "builder", "priority": 3, "kind": "bug", "requested_by": "koi", **meta}
    return e.board.create(autoideas.PREFIX + title, **meta)


def mine(e, title="My idea", **meta):
    return e.board.create(title, **{"status": "planned", "role": "builder", "priority": 5, "requested_by": ME, **meta})


def running(e):
    return [r["ticket_id"] for r in e.store.active_runs()]


def code_of(e, tid):
    snap = json.loads(e.store.get("queue"))
    assert snap["unexplained"] == []
    return next((r["code"] for r in queue.entry(snap, tid)[1].get("reasons") or []), "")


@pytest.mark.parametrize("window", ["week", "session"])
def test_the_persons_ticket_goes_first_while_usage_is_tight(cfg, window):
    e = engine(cfg, window)
    c, m = chore(e), mine(e)  # koi's is a bug of a higher priority: it would win
    e.tick()
    assert running(e) == [m.id] and code_of(e, c.id) == "yours_first"
    lost = queue.entry(queue.load(e.store), c.id)[1]["lost_to"]
    assert lost == {"ticket": m.id, "part": "gives_way", "mine": True, "theirs": False}


def test_only_own_tickets_wait_for_the_week_but_not_for_the_session(cfg):
    e = engine(cfg, "week")
    c = chore(e)
    e.tick()
    assert running(e) == [] and code_of(e, c.id) == "yours_first"
    assert e._solo_supervisor().last_gate_info["kind"] == "week_pace"  # koi still says why it is slow
    e.budget.paced = ("session",)
    e.tick()
    assert running(e) == [c.id]


def test_they_go_on_by_themselves_when_usage_is_back_on_pace(cfg):
    e = engine(cfg, "week")
    c = chore(e)
    e.tick()
    assert running(e) == []
    e.budget.paced, e.budget.allowed = (), 3
    e.tick()
    assert running(e) == [c.id]


@pytest.mark.parametrize("meta", [{"priority": 1}, {"hotfix": True}, {"gate": {"id": "G1", "state": "approved"}},
                                  {"branch": "koi/T-1-x"}, {"human_status": "planned"}])
def test_what_is_urgent_wanted_or_begun_is_not_held(cfg, meta):
    e = engine(cfg, "week")
    c = chore(e, **meta)
    assert yours_first.look(e, [c], e.board.tickets()) == set()


def test_an_own_ticket_in_review_goes_on(cfg):
    e = engine(cfg)
    c = chore(e)
    e.tick()  # on pace: it is built
    e.budget.paced = ("week",)
    for _ in range(12):
        e.tick()
        if any(r["role"] == "reviewer" for r in e.store.runs(c.id)):
            return
    raise AssertionError(e.board.get(c.id).status)


def test_raising_a_ticket_ends_its_wait_and_lowering_it_brings_it_back(cfg):
    e = engine(cfg, "week")
    c = chore(e)
    waits = lambda: bool(yours_first.look(e, [e.board.get(c.id)], e.board.tickets()))  # noqa: E731
    assert waits()
    ops.set_priority(e.board, c.id, 4)
    assert waits() and yours_first.RAISED not in e.board.get(c.id).meta
    ops.set_priority(e.board, c.id, 2)
    assert not waits()
    ops.set_priority(e.board, c.id, 5)
    assert waits()


def test_a_ticket_yours_needs_does_not_wait(cfg):
    e = engine(cfg, "week")
    parent = chore(e, "Big", status="split", branch="koi/T-1-big")
    part, other = chore(e, "Part", parent=parent.id), chore(e, "Other")
    partner = chore(e, "Partner", ships_with=[part.id])
    mine(e, depends_on=[parent.id])
    tickets = e.board.tickets()
    assert yours_first.look(e, [part, other, partner], tickets) == {other.id}


def test_parts_of_a_split_own_ticket_wait_too(cfg):
    e = engine(cfg, "week")
    parent = chore(e, status="split", branch="koi/T-1-big")
    part = e.board.create("Part", status="planned", parent=parent.id, requested_by="koi", priority=4)
    assert yours_first.look(e, [part], e.board.tickets()) == {part.id}


def test_a_part_of_a_split_you_raised_counts_as_yours(cfg):
    e = engine(cfg, "session", allowed=3)  # room for both, and the session alone holds nothing back
    parent = chore(e, "Big", status="split", branch="koi/T-1-big", person_raised=True)
    part, other = chore(e, "Part", parent=parent.id), chore(e, "Other")
    e.tick()
    assert running(e) == [part.id] and code_of(e, other.id) == "yours_first"


def test_a_waiting_own_ticket_takes_no_role_slot_or_file_from_yours(cfg):
    e = engine(cfg, "session")
    cfg.roles["builder"].max_parallel = cfg.limits.max_same_file = 1
    chore(e, touches=["a.py"])
    m = mine(e, touches=["a.py"])
    e.tick()
    assert running(e) == [m.id]


def test_another_projects_ticket_on_the_same_subscription_goes_first(cfg):
    e = engine(cfg, "session")
    sup = Supervisor.solo(e)
    c, m = chore(e), mine(e)
    yours_first.look(e, [c, m], e.board.tickets())
    other = type("E", (), {"budget": e.budget, "gives_way": set(), "persons_ready": {m.id},
                           "is_command_role": staticmethod(lambda r: False)})()
    yours_first.note_ready(sup, [(e, c, "builder"), (other, m, "builder")])
    assert yours_first.holds(sup, e, c, "builder")
    other.budget = FixedBudget()  # its own budget: it does not wait for the same usage
    yours_first.note_ready(sup, [(e, c, "builder"), (other, m, "builder")])
    assert not yours_first.holds(sup, e, c, "builder")


def test_a_run_on_another_tool_waits_only_for_a_ready_ticket_of_yours(cfg, monkeypatch):
    e = engine(cfg, "week")
    sup, c = Supervisor.solo(e), chore(e)
    yours_first.look(e, [c], e.board.tickets())
    yours_first.note_ready(sup, [])
    assert yours_first.holds(sup, e, c, "builder")
    monkeypatch.setattr(e, "is_unmetered_by_claude", lambda t, role: True)
    assert not yours_first.holds(sup, e, c, "builder")
    m = mine(e)
    yours_first.look(e, [c, m], e.board.tickets())
    yours_first.note_ready(sup, [(e, c, "builder"), (e, m, "builder")])
    assert yours_first.holds(sup, e, c, "builder")  # it would take the slot of yours


def test_api_billing_changes_nothing(cfg):
    cfg.billing.mode = "api"
    e = engine(cfg)
    e.budget = ApiBudget(cfg, e.store)
    assert e.budget.gate().paced == ()
    c = chore(e)
    e.tick()
    assert running(e) == [c.id]


def test_the_gate_names_every_window_ahead_of_its_pace(cfg, tmp_path):
    assert Clock(cfg, tmp_path).budget.gate().paced == ()
    assert Clock(cfg, tmp_path, week=(27, 20)).budget.gate().paced == ("week",)
    assert Clock(cfg, tmp_path, week=(27, 20), session=(35, 10)).budget.gate().paced == ("session", "week")
    paused = Clock(cfg, tmp_path, week=(45, 20)).budget.gate()
    assert paused.allowed == 0 and paused.paced == ("week",)
    c = Clock(cfg, tmp_path, week=(27, 20))
    assert c.budget.gate().paced and (setattr(c, "week", 0) or c.budget.gate().paced == ())  # a new week is on pace
    cfg.billing.pace = "burst"
    assert c.budget.gate().paced == ()


def test_the_terminal_and_the_dashboard_get_the_same_reason(cfg):
    e = engine(cfg, "week")
    c = chore(e)
    e.tick()
    snap = queue.load(e.store)
    r = queue.entry(snap, c.id)[1]["reasons"][0]  # what /api/queue sends
    assert r["text"] == limit_reasons.reason("yours_first")["text"] == "your tickets first while usage is tight"
    assert glance.wait_label(r["code"], r) == "waiting · after yours"
    text = why.ticket(cfg, e.board, e.store, c.id, True)
    assert "Your tickets first while usage is tight." in text and "Ends when usage is back on pace." in text
    assert "billing.pace" in text


def test_across_projects_an_own_ticket_of_a_higher_priority_ranks_after_yours(home, tmp_path):
    """One agent for both: alpha is on the paced subscription, beta has a budget of its own, so nothing holds alpha's."""
    for name in ("alpha", "beta"):
        projects.init_project(make_repo(tmp_path, name), name)
    paths.global_config().write_text("max_agents_total: 1\n")
    sup, _ = supervisor(agent=lambda role, spec: None)
    sup.refresh_projects()
    alpha, beta = sup.engines["alpha"], sup.engines["beta"]
    sup.sub_budget.gate = Paced(3, "session").gate
    beta.budget = FixedBudget(3)
    c, m = chore(alpha, priority=2), mine(beta)
    sup.tick()
    assert running(beta) == [m.id] and running(alpha) == []
    assert alpha.gives_way == {c.id}
