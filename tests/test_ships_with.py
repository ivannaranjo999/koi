"""Tickets that ship together (`ships_with`) merge as one group: all ready, one workspace, one verify, one push."""

import pytest

from koi import gitops

from conftest import git, write_result
from test_engine import make_engine, run_until_quiet

pytestmark = pytest.mark.usefixtures("manual_release")


@pytest.fixture(autouse=True)
def no_proof_gate(cfg):
    cfg.proof.mode = "off"  # these agents leave no proof; the gate has its own tests


def _with_remote(cfg, tmp_path):
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("remote", "add", "origin", str(remote), cwd=cfg.repo)
    git("push", "-q", "-u", "origin", "main", cwd=cfg.repo)
    cfg.git.push = True
    cfg.git.auto_merge = True
    return remote


def agent(shared=False):
    """Each ticket adds its own file; with shared=True both also write the same file differently (conflict)."""
    def play(role, spec):
        repo = spec.workdir / "repo"
        if role == "programmer":
            (repo / f"{spec.ticket_id}.py").write_text(f"x = {spec.run_id}\n")
            if shared:
                (repo / "shared.py").write_text(f"owner = '{spec.ticket_id}'\n")
            git("add", ".", cwd=repo)
            git("commit", "-q", "-m", f"{spec.ticket_id}: work", cwd=repo)
            write_result(spec, {"status": "success", "summary": "built"})
        elif role == "reviewer":
            write_result(spec, {"status": "success", "verdict": "approve", "summary": "ok"})
        elif role == "tester":
            write_result(spec, {"status": "success", "verdict": "pass", "summary": "ok"})
    return play


def _count_pushes(monkeypatch):
    calls = []
    real = gitops.publish_merge

    def counting(*a, **k):
        calls.append(a)
        return real(*a, **k)

    monkeypatch.setattr(gitops, "publish_merge", counting)
    return calls


def _msgs(e):
    return [r["message"] for r in e.store.events(1000)]


def _pair(e, second_status="paused"):
    a = e.board.create("Read new layout", status="planned", role="programmer", ships_with=["T-002"])
    b = e.board.create("Migrate layout", status=second_status, role="programmer")
    return a, b


def test_ships_with_property_and_create_keep_the_key(cfg):
    e = make_engine(cfg, agent())
    a = e.board.create("A", ships_with="2")
    assert e.board.get(a.id).ships_with == ["T-002"]
    plain = e.board.create("Plain")
    assert "ships_with" not in plain.meta and plain.ships_with == []


def test_ship_group_is_symmetric_transitive_and_ordered(cfg):
    e = make_engine(cfg, agent())
    a = e.board.create("A")
    b = e.board.create("B", ships_with=["T-001"], depends_on=["T-003"])
    c = e.board.create("C", ships_with=["T-002", "T-099"])
    solo = e.board.create("Solo")
    for t in (a, b, c):
        group, missing = e.ship_group(e.board.get(t.id))
        assert [x.id for x in group] == ["T-001", "T-003", "T-002"]  # B depends on C, so C first
        assert missing == ["T-099"]
    group, missing = e.ship_group(solo)
    assert [x.id for x in group] == [solo.id] and missing == []


def test_partner_not_ready_nothing_merges_then_all_merge_once(cfg, tmp_path, monkeypatch):
    cfg.git.check_command = "off"  # these tests are about the merge-time verify
    remote = _with_remote(cfg, tmp_path)
    cfg.git.verify_command = "make test"
    pushes = _count_pushes(monkeypatch)
    e = make_engine(cfg, agent())
    a, b = _pair(e)
    run_until_quiet(e, 8)
    assert e.board.get(a.id).status == "ready_to_merge"
    assert pushes == [] and e.runner.verified == []
    assert f"{a.id}.py" not in git("ls-tree", "--name-only", "main", cwd=remote)
    assert any("waits for T-002" in m for m in _msgs(e))
    e.sync_remote(force=True)  # the retry loop must not merge it alone either
    assert e.board.get(a.id).status == "ready_to_merge" and pushes == []

    e.board.update(b.id, status="planned")
    run_until_quiet(e, 8)
    a, b = e.board.get(a.id), e.board.get(b.id)
    assert (a.status, b.status) == ("done", "done")
    assert a.meta["merged"] == b.meta["merged"]
    assert len(pushes) == 1 and e.runner.verified == ["make test"]
    files = git("ls-tree", "--name-only", "main", cwd=remote)
    assert f"{a.id}.py" in files and f"{b.id}.py" in files
    subjects = git("log", "--format=%s", "-n", "2", "main", cwd=remote).splitlines()
    assert [s.split(":")[0] for s in subjects] == [b.id, a.id]  # merged in order a, b
    assert "koi/" not in git("ls-remote", "--heads", str(remote), cwd=cfg.repo)
    assert set(e._unreleased_ids()) >= {a.id, b.id}
    e.sync_remote(force=True)  # nothing left to do, no double "merged" events
    assert sum("merged" in m for m in _msgs(e)) == 1


def test_unknown_partner_waits(cfg, tmp_path, monkeypatch):
    _with_remote(cfg, tmp_path)
    pushes = _count_pushes(monkeypatch)
    e = make_engine(cfg, agent())
    a = e.board.create("Lonely", status="planned", role="programmer", ships_with=["T-050"])
    run_until_quiet(e, 6)
    e.sync_remote(force=True)
    assert e.board.get(a.id).status == "ready_to_merge" and pushes == []


def test_group_conflict_pushes_nothing_and_routes_the_conflicting_ticket(cfg, tmp_path, monkeypatch):
    remote = _with_remote(cfg, tmp_path)
    cfg.limits.conflict_resolver = False  # today's path; group + resolver is in test_conflicts.py
    pushes = _count_pushes(monkeypatch)
    e = make_engine(cfg, agent(shared=True))
    a, b = _pair(e)
    run_until_quiet(e, 8)
    e.board.update(b.id, status="planned")
    for _ in range(4):  # b: programmer, reviewer, tester, then the group merge
        e.tick()
    a, b = e.board.get(a.id), e.board.get(b.id)
    assert pushes == []
    assert "shared.py" not in git("ls-tree", "--name-only", "main", cwd=remote)
    assert a.status == "ready_to_merge"  # merged first, fine on its own
    assert b.status != "done" and int(b.meta.get("conflicts") or 0) == 1
    text = e.board.handoffs(b.id)[-1].read_text()
    assert "Merge conflict" in text and a.id in text


def test_group_verify_failure_pushes_nothing_and_bounces_the_last(cfg, tmp_path, monkeypatch):
    cfg.git.check_command = "off"  # these tests are about the merge-time verify
    remote = _with_remote(cfg, tmp_path)
    cfg.git.verify_command = "make test"
    pushes = _count_pushes(monkeypatch)
    e = make_engine(cfg, agent())
    e.runner.verify_result = (1, "2 failed")
    a, b = _pair(e)
    run_until_quiet(e, 8)
    e.board.update(b.id, status="planned")
    for _ in range(4):
        e.tick()
    a, b = e.board.get(a.id), e.board.get(b.id)
    assert pushes == [] and e.runner.verified == ["make test"]
    assert f"{a.id}.py" not in git("ls-tree", "--name-only", "main", cwd=remote)
    assert a.status == "ready_to_merge"
    assert b.status == "in_progress" and b.meta["bounces"] == 1
    for t in (a, b):
        assert "2 failed" in e.board.handoffs(t.id)[-1].read_text()


def test_publish_without_auto_merge_waits_then_publishes_all(cfg, tmp_path):
    remote = _with_remote(cfg, tmp_path)
    cfg.git.auto_merge = False
    e = make_engine(cfg, agent())
    a, b = _pair(e)
    run_until_quiet(e, 8)
    e.sync_remote(force=True)
    assert "koi/" not in git("ls-remote", "--heads", str(remote), cwd=cfg.repo)  # nothing pushed while waiting
    e.board.update(b.id, status="planned")
    run_until_quiet(e, 8)
    heads = git("ls-remote", "--heads", str(remote), cwd=cfg.repo)
    assert e.board.get(a.id).meta["branch"] in heads and e.board.get(b.id).meta["branch"] in heads
    assert sum("merge together with" in m for m in _msgs(e)) == 2


def test_planner_import_maps_ships_with_symmetrically(cfg):
    def splitter(role, spec):
        if role == "planner":
            d = spec.workdir / "out" / "tickets"
            (d / "01-reader.md").write_text("---\ntitle: Reader\nrole: programmer\n---\n## Plan\nx\n")
            (d / "02-migration.md").write_text(
                "---\ntitle: Migration\nrole: programmer\nships_with: [01]\ndepends_on: [01]\n---\n## Plan\ny\n")
            (d / "03-other.md").write_text("---\ntitle: Other\nrole: programmer\n---\n## Plan\nz\n")
            write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(cfg, splitter)
    e.board.create("Big goal")
    e.tick()
    e.tick()
    r, m, o = e.board.get("T-002"), e.board.get("T-003"), e.board.get("T-004")
    assert r.ships_with == ["T-003"] and m.ships_with == ["T-002"]
    assert m.depends_on == []  # depending on a ship partner would deadlock
    assert "ships_with" not in o.meta


def test_role_prompts_teach_ships_with_and_backward_compatibility():
    from koi import prompts

    planner = prompts.system_prompt("planner")
    assert "ships_with: [02]" in planner and "old AND the new" in planner
    for role in ("reviewer", "tester"):
        text = prompts.system_prompt(role)
        assert "old format" in text and "ships_with" in text
