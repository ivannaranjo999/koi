"""Fair share of free agent slots between projects (T-519): with one free slot, projects start in turn."""

import pytest

from koi import config as config_mod, paths, projects, settings
from koi.board import Board
from koi.engine import Engine
from koi.supervisor_parts.fairness import StartOrder

from test_supervisor_web import home, make_repo, supervisor  # noqa: F401  (home: the fixture of those tests)


@pytest.fixture
def starts(monkeypatch):
    """Records the project of every started run; the run stays active until the test frees its slot."""
    log = []

    def fake_start(self, t, role, tool_override=None):
        self.store.add_run(t.id, role, "fake")
        log.append(self.cfg.name)

    monkeypatch.setattr(Engine, "start_run", fake_start)
    return log


def _project(tmp_path, name, tickets):
    """A project with `tickets` planned tickets; each is a (kind, priority) pair."""
    pdir = projects.init_project(make_repo(tmp_path, name), name)
    board = Board(pdir / "board")
    for kind, priority in tickets:
        t = board.create(f"{name} job")
        board.update(t.id, status="planned", role="programmer", kind=kind, priority=priority)
    return name


def _rounds(sup, n, keep=()):
    """One scheduling round per slot freed: the run that took the slot ends before the next round."""
    for _ in range(n):
        sup.schedule()
        for e in sup.engines.values():
            if e.cfg.name in keep:
                continue
            for r in e.store.active_runs():
                e.store.update_run(r["id"], status="finished")


def _setup(tmp_path, names, tickets, total):
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text(f"max_agents_total: {total}\n")
    for name in names:
        _project(tmp_path, name, tickets[name])
    sup, _ = supervisor()
    sup.refresh_projects()
    return sup


def test_two_projects_with_equal_tickets_share_one_slot_in_turn(home, starts, tmp_path):
    sup = _setup(tmp_path, ["alpha", "beta"],
                 {"alpha": [("feature", 3)] * 6, "beta": [("feature", 3)] * 6}, total=1)
    _rounds(sup, 12)
    assert starts.count("alpha") == 6 and starts.count("beta") == 6
    assert starts == ["alpha", "beta"] * 6  # registered order only decides the first round


def test_three_projects_share_one_slot_equally(home, starts, tmp_path):
    names = ["alpha", "beta", "gamma"]
    sup = _setup(tmp_path, names, {n: [("feature", 3)] * 6 for n in names}, total=1)
    _rounds(sup, 12)
    assert [starts.count(n) for n in names] == [4, 4, 4]
    assert starts[:6] == ["alpha", "beta", "gamma", "alpha", "beta", "gamma"]


@pytest.mark.parametrize("alpha_ticket, beta_ticket, first", [
    (("bug", 4), ("feature", 1), "alpha"),  # a bug goes first, even with a lower priority number elsewhere
    (("feature", 1), ("feature", 3), "alpha"),  # a higher priority goes first
    (("feature", 4), ("feature", 1), "beta"),
])
def test_bugs_and_priority_still_win_over_fairness(home, starts, tmp_path, alpha_ticket, beta_ticket, first):
    sup = _setup(tmp_path, ["alpha", "beta"],
                 {"alpha": [alpha_ticket] * 3, "beta": [beta_ticket] * 3}, total=1)
    _rounds(sup, 3)
    assert starts == [first] * 3  # the winner keeps the slot while it has a ticket


def test_a_project_at_its_limit_does_not_hold_up_the_others(home, starts, tmp_path):
    sup = _setup(tmp_path, ["alpha", "beta"],
                 {"alpha": [("feature", 3)] * 3, "beta": [("feature", 3)] * 6}, total=2)
    settings.set_value("project", "alpha", "billing.max_parallel", 1)  # alpha's own limit: its one agent is running
    sup.engines["alpha"].cfg = config_mod.load("alpha")
    sup.engines["alpha"].store.add_run("T-900", "programmer", "fake")
    _rounds(sup, 5, keep=("alpha",))
    assert starts == ["beta"] * 5


def test_start_order_puts_the_longest_wait_first():
    order = StartOrder()
    assert sorted(["beta", "alpha"], key=lambda n: order.key(n, {"beta": 0, "alpha": 1}[n])) == ["beta", "alpha"]
    order.started("beta")
    order.started("alpha")
    assert sorted(["alpha", "beta"], key=lambda n: order.key(n, {"alpha": 0, "beta": 1}[n])) == ["beta", "alpha"]
    order.started("alpha")
    assert order.key("alpha", 0) > order.key("beta", 1)  # alpha started last: beta goes first
    assert order.key("gamma", 2) < order.key("beta", 1)  # never started: before any that did
