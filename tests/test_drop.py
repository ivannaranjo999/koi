"""Drop a ticket: "we will not do this" (T-201). Hidden, recoverable, and nothing waits for it forever."""

import json

import pytest

from koi import autoideas, drop_ops, dropped, gitclean, needs, ops
from koi.board import HUMAN_STATUS
from koi.cli import main
from koi.store import Store
from koi.views import cost, why
from koi.web import common
from koi.web.api_actions import post_action
from koi.web.api_activity import actions_view
from koi.web.api_board import project_detail, ticket_detail
from koi.web.common import ApiError

from conftest import git
from engine_helpers import _planned, make_engine
from test_person_stop import engine as running_engine
from screens import status


def drop(e, tid, reason="nobody needs it", parts=False):
    return drop_ops.drop(e.store, e.board, tid, reason, parts)


@pytest.fixture
def e(cfg):
    return make_engine(cfg, lambda role, spec: None)


def split(e, n=2):
    p = e.board.create("Parent", status="split")
    return p, [e.board.create(f"Part {i}", status="planned", parent=p.id) for i in range(n)]


def test_drop_stops_the_agent_and_keeps_its_work_as_a_tag(cfg):
    e = running_engine(cfg)
    t = _planned(e)
    e.tick()
    run = e.store.active_runs()[0]
    branch = e.board.get(t.id).meta["branch"]
    msg, ids = drop(e, t.id)
    assert ids == [t.id] and msg == f"{t.id} dropped"
    e.tick(); e.tick()
    t = e.board.get(t.id)
    assert e.runner.stopped == [run["handle"]] and e.store.run(run["id"])["status"] == "interrupted"
    assert (t.status, t.meta["branch"], t.meta[dropped.TAG]) == ("dropped", None, f"dropped/{t.id}")
    assert t.meta[dropped.REASON] == "nobody needs it" and "dropped: nobody needs it" in t.body
    assert not git("branch", "--list", branch, cwd=cfg.repo)
    assert f"wip{run['id']}.py" in git("ls-tree", "--name-only", f"dropped/{t.id}", cwd=cfg.repo)
    assert not e.store.active_runs() and len(e.runner.started) == 1


def _use(e, how, tid):
    """Make one kind of work need the ticket's branch; returns what ends it."""
    if how == "run":
        rid = e.store.add_run(tid, "tester", "opus")
        return lambda: e.store.update_run(rid, status="finished")
    if how == "landing":
        e._landing = tid
        return lambda: setattr(e, "_landing", None)
    name, key, ctx = {"refresh": ("_refreshing", tid, {}), "parked": ("_parked_merge", tid, {}),
                      "merge": ("_merges", tid, {"members": [tid]}),
                      "member": ("_merges", "T-099", {"members": ["T-099", tid]})}[how]
    getattr(e, name)[key] = ctx
    return getattr(e, name).clear


@pytest.mark.parametrize("how", ["run", "refresh", "merge", "member", "parked", "landing"])
def test_a_branch_in_use_waits(cfg, how):
    e = running_engine(cfg)
    git("branch", "koi/T-001-x", cwd=cfg.repo)
    t = e.board.create("X", status="dropped", branch="koi/T-001-x")
    end = _use(e, how, t.id)
    e.settle_dropped()
    assert e.board.get(t.id).meta["branch"]
    end()
    e.settle_dropped()
    assert e.board.get(t.id).meta["branch"] is None


def test_a_parked_merge_does_not_hold_the_branch_of_a_dropped_ticket(cfg):
    e = running_engine(cfg)
    git("branch", "koi/T-001-x", cwd=cfg.repo)
    t = e.board.create("X", status="ready_to_merge", branch="koi/T-001-x")
    e._park_merge(e.board.get(t.id), "no free slot")
    drop(e, t.id)
    e.tick(); e.tick()
    assert t.id not in e._parked_merge and e.board.get(t.id).meta["branch"] is None


def test_retire_branch_never_overwrites_another_tag(repo):
    git("branch", "b1", cwd=repo)
    assert gitclean.retire_branch(repo, "b1", "T-001", None) == "dropped/T-001"
    git("commit", "-q", "--allow-empty", "-m", "more", cwd=repo)
    git("branch", "b2", cwd=repo)
    assert gitclean.retire_branch(repo, "b2", "T-001", None) == "dropped/T-001-2"
    assert gitclean.retire_branch(repo, "gone", "T-001", None) is None
    assert git("branch", "--list", "b*", cwd=repo) == ""


def test_refusals_change_nothing(e):
    done = e.board.create("Done", status="done")
    merged = e.board.create("Merged", status="needs_human", return_to="done")
    idea = e.board.create("Idea")
    for tid, reason in ((done.id, "x"), (merged.id, "x"), (idea.id, "  ")):
        with pytest.raises(ValueError):
            drop(e, tid, reason)
    assert [t.status for t in e.board.tickets()] == ["done", "needs_human", "backlog"]
    drop(e, idea.id)
    with pytest.raises(ValueError, match="already"):
        drop(e, idea.id)


def test_parent_with_its_parts(e):
    p, (a, b) = split(e)
    assert f"{a.id}, {b.id} stay open" in drop(e, p.id)[0]
    assert e.board.get(a.id).status == "planned"
    drop_ops.undrop(e.store, e.board, p.id)
    assert e.board.get(p.id).status == "split"  # it still has parts
    assert drop(e, p.id, parts=True)[1] == [p.id, a.id, b.id]
    assert {t.status for t in e.board.tickets()} == {"dropped"}


def test_dropping_all_parts_closes_the_parent_as_dropped(e):
    p, (a, b) = split(e)
    drop(e, a.id)
    e.prepare_schedule()
    assert e.board.get(p.id).status == "split"
    drop(e, b.id)
    e.prepare_schedule()
    assert e.board.get(p.id).status == "dropped" and e.board.get(p.id).meta[dropped.REASON] == dropped.ALL_PARTS
    assert "Split" in drop_ops.undrop(e.store, e.board, a.id)
    e.prepare_schedule()
    assert (e.board.get(p.id).status, e.board.get(a.id).status) == ("split", "backlog")


def test_parent_with_a_done_part_is_done(e):
    p, (a, b) = split(e)
    drop(e, a.id)
    e.board.update(b.id, status="done")
    e.prepare_schedule()
    assert e.board.get(p.id).status == "done"


@pytest.mark.parametrize("link", ["depends_on", "ships_with"])
def test_dependents_are_flagged_until_a_person_decides(cfg, e, link):
    x = e.board.create("X", status="planned")
    y = e.board.create("Y", status="planned", **{link: [x.id]})
    assert y.id in drop(e, x.id)[0]
    n = next(n for n in needs.items(cfg, e.store, e.board.tickets()) if n.kind == "dropped")
    assert (n.ticket, n.id, n.text, n.waits) == (y.id, x.id, f"depends on dropped {x.id}", True)
    assert n.command == f"koi set {y.id} without={x.id}"
    # the ticket card asks about one ticket only: same answer
    assert [i.kind for i in needs.ticket_items(cfg, e.store, [e.board.get(y.id)])] == ["dropped"]
    # "work waits" is true for both links: the ticket cannot start, or cannot merge
    assert not e.ready(e.board.get(y.id), e.board.tickets()) if link == "depends_on" else (
        e.ship_state(e.board.get(y.id))[1] == [x.id])
    drop_ops.without(e.board, y.id, x.id)
    assert e.ship_state(e.board.get(y.id))[1] == []
    assert e.board.get(y.id).meta[link] == []
    assert not needs.items(cfg, e.store, e.board.tickets()) and e.ready(e.board.get(y.id), e.board.tickets())
    with pytest.raises(ValueError):
        drop_ops.without(e.board, y.id, x.id)


def test_queue_says_it_depends_on_a_dropped_ticket(e):
    x = e.board.create("X", status="dropped")
    y = e.board.create("Y", status="planned", depends_on=[x.id])
    e.tick()
    snap = json.dumps(json.loads(e.store.get("queue") or "{}")) if e.store.get("queue") else json.dumps(e.reasons.all(), default=str)
    assert f"depends on dropped {x.id}" in snap and y.id in snap


def test_a_dropped_partner_does_not_hold_the_ticket_it_names(cfg, e):
    a = e.board.create("A", status="ready_to_merge", branch="a")
    e.board.create("B", status="dropped", ships_with=[a.id])
    assert e.ship_state(e.board.get(a.id))[1] == []
    assert not needs.items(cfg, e.store, e.board.tickets())  # nothing waits, so nobody is asked


def test_undrop_puts_it_back_in_ideas(e):
    t = e.board.create("T", status="review", attempts=2, dropped_tag="dropped/T-001")
    drop(e, t.id)
    msg = drop_ops.undrop(e.store, e.board, t.id)
    t = e.board.get(t.id)
    assert (t.status, t.meta["attempts"], t.meta[dropped.REASON], t.meta[HUMAN_STATUS]) == ("backlog", 0, None, "backlog")
    assert "Ideas" in msg and "dropped/T-001" in msg
    with pytest.raises(ValueError):
        drop_ops.undrop(e.store, e.board, t.id)


def test_a_dropped_idea_of_koi_is_not_filed_again(e):
    f = autoideas.Finding("doctor", "k:1", "Fix it", "why", "x.py", "chore", "quality")
    t = e.file_idea(f)
    drop(e, t.id)
    assert e.file_idea(f) is None and len(e.board.tickets()) == 1
    drop_ops.undrop(e.store, e.board, t.id)
    assert not e.suppressed("k:1")


def test_not_counted_as_done_and_no_open_work(cfg, e):
    t = e.board.create("Gone", status="planned")
    built = e.board.create("Built", status="done")
    for tid, usd in ((t.id, 8.0), (built.id, 2.0)):
        e.store.update_run(e.store.add_run(tid, "builder", "opus"), status="finished", cost_usd=usd)
    drop(e, t.id)
    assert e.project_state()[0] == "idle"
    d = cost.data(cfg, e.store, e.board, "month")
    assert (d["done"], d["avg_done"]) == (1, 2.0)
    assert "no open tickets" in status(cfg, e.store, e.board, running=False)
    assert "It was dropped: nobody needs it." in why.ticket(cfg, e.board, e.store, t.id, True)


# ---------------------------------------------------------------- the commands
@pytest.fixture
def cli(cfg, monkeypatch):
    monkeypatch.setattr("koi.config.find_project", lambda name=None: cfg)
    from koi.board import Board
    return Board.for_config(cfg)


def test_cli_drop_ls_and_undrop(cli, capsys):
    t, other = cli.create("Kubernetes runner"), cli.create("Other")
    assert main(["delete", t.id, "--reason", "not needed"]) == 0
    assert main(["get", "tickets", "-o", "id"]) == 0
    assert capsys.readouterr().out.split("\n")[1:] == [other.id, ""]
    main(["get", "tickets", "-o", "id", "-s", "dropped"])
    main(["get", "tickets", "-o", "id", "-a"])
    assert capsys.readouterr().out.split() == [t.id, other.id, t.id]
    main(["get", t.id])
    assert "not needed" in capsys.readouterr().out
    assert main(["set", t.id, "status=backlog"]) == 0 and cli.get(t.id).status == "backlog"


@pytest.mark.parametrize("args", [["retry"], ["retry", "--to", "planned"], ["resume"], ["pause"], ["set", "status=done"],
                                  ["set", "status=planned"], ["set", "title=New"], ["set", "title=New", "status=backlog"]])
def test_cli_only_undrop_takes_a_ticket_out_of_dropped(cli, capsys, args):
    t = cli.create("X")
    main(["delete", t.id, "-r", "no"])
    before = cli.get(t.id).path.read_text()
    assert main([args[0], t.id, *args[1:]]) == 1
    assert f"koi set {t.id} status=backlog" in capsys.readouterr().err and cli.get(t.id).path.read_text() == before
    assert main(["set", t.id, "status=backlog"]) == 0 and cli.get(t.id).status == "backlog"


def test_cli_needs_a_reason_and_a_word_about_parts(cli, capsys):
    p = cli.create("Parent", status="split")
    k = cli.create("Part", status="planned", parent=p.id)
    for args in (["delete", p.id], ["delete", "ticket", p.id]):
        with pytest.raises(SystemExit):
            main(args)
        assert "--reason" in capsys.readouterr().err
    assert main(["delete", p.id, "-r", "no"]) == 1
    assert "--parts" in capsys.readouterr().err and cli.get(p.id).status == "split"
    assert main(["delete", p.id, "-r", "no", "--parts"]) == 0
    assert cli.get(k.id).status == "dropped"


def test_cli_asks_in_a_terminal(cli, monkeypatch):
    p = cli.create("Parent", status="split")
    k = cli.create("Part", status="planned", parent=p.id)
    monkeypatch.setattr("koi.prompt.interactive", lambda args=None: True)
    monkeypatch.setattr("koi.prompt.ask", lambda *a, **k: "too much work")
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: False)
    assert main(["delete", p.id]) == 0
    assert (cli.get(p.id).status, cli.get(k.id).status) == ("dropped", "planned")
    assert cli.get(p.id).meta[dropped.REASON] == "too much work"


def test_cli_set_without(cli, capsys):
    x = cli.create("X", status="dropped")
    y = cli.create("Y", status="planned", depends_on=[x.id])
    main(["get", "todo"])
    assert f"koi set {y.id} without={x.id}" in capsys.readouterr().out
    assert main(["set", y.id, f"without={x.id}"]) == 0 and cli.get(y.id).depends_on == []
    assert main(["set", y.id, f"without={x.id}"]) == 1


# ---------------------------------------------------------------- the dashboard
def test_dashboard_drop_needs_you_and_undrop(cfg, cli, monkeypatch):
    monkeypatch.setattr(common, "load_project", lambda name: cfg)
    monkeypatch.setattr("koi.config.projects", lambda *a, **k: [cfg.name])
    x = cli.create("X", status="planned")
    y = cli.create("Y", status="planned", depends_on=[x.id])
    url = f"/api/projects/{cfg.name}/tickets"
    with pytest.raises(ApiError):
        post_action(f"{url}/{x.id}/drop", {})
    assert cli.get(x.id).status == "planned"
    assert "dropped" in post_action(f"{url}/{x.id}/drop", {"reason": "no"})["message"]
    assert ticket_detail(cfg.name, x.id)["dropped"] == "It was dropped: no."
    d = project_detail(cfg.name)
    assert d["columns"][-1]["id"] == "done" and d["closed"]["total"] == 1 and x.id not in d["deps"]["critical_path"]
    for action in ("retry", "resume", "pause", "done"):
        with pytest.raises(ApiError, match="koi set T-1 status=backlog"):
            post_action(f"{url}/{x.id}/{action}", {})
    assert cli.get(x.id).status == "dropped"
    row = next(a for a in actions_view()["actions"] if a["kind"] == "dropped")
    assert (row["ticket"], row["id"]) == (y.id, x.id) and row["blocks_line"].startswith("Blocks only this ticket")
    post_action(f"{url}/{y.id}/without", {"ticket": x.id})
    assert not actions_view()["actions"]
    post_action(f"{url}/{x.id}/undrop", {})
    assert cli.get(x.id).status == "backlog"
    with pytest.raises(ApiError):
        post_action(f"{url}/T-999/drop", {"reason": "no"})
