"""One agent per file (T-389): who holds a file, who waits for it, and what `koi ls` says about it."""

import json
from types import SimpleNamespace as N

import pytest

from koi import cli, config as config_mod, ops, paths, projects, same_files

from engine_helpers import FixedBudget, happy_agent, make_engine
from workflows import old_roles


def _engine(cfg, cap=1, script=happy_agent, parallel=4):
    cfg.limits.max_same_file = cap
    cfg.billing.max_parallel = parallel
    cfg.roles["builder"].max_parallel = parallel
    return make_engine(cfg, script, FixedBudget(parallel))


def _planned(e, title, *touches, **meta):
    return e.board.create(title, status="planned", role="programmer", touches=list(touches), **meta)


def _holder(e, *touches, status="in_progress", **meta):
    return e.board.create("Holder", status=status, role="programmer", branch="koi/holder", touches=list(touches), **meta)


def _can_start(e):
    return {t.id for t, _ in e.candidates()}


def _waits(e, tid):
    return next((r for r in e.reasons.for_ticket(tid) if r.code == "same_files"), None)


def _tk(i, ships=(), deps=(), files=()):
    return N(id=f"T-{i}", ships_with=[f"T-{s}" for s in ships], depends_on=[f"T-{d}" for d in deps], touches=list(files))


# ------------------------------------------------------------------ settings
def test_new_projects_get_one_and_old_ones_keep_three(repo):
    projects.init_project(repo, "demo")
    path = paths.project_config("demo")
    text = path.read_text()
    line = next(ln for ln in text.splitlines(True) if "max_same_file" in ln)

    def loaded(content):
        path.write_text(content)
        return config_mod.load("demo").limits.max_same_file

    assert loaded(text) == 1
    assert loaded(text.replace(line, "")) == 3
    assert loaded(text.replace(line, "  max_same_file: 3\n")) == 3


# ------------------------------------------------------------------ pure rules
def test_blockers_name_only_the_files_at_the_cap():
    held = [("T-1", ["src/a.py"]), ("T-2", ["src/a.py", "src/b.py"])]
    ts = [_tk(i) for i in (1, 2, 3)]
    files = ["./src/a.py", "src/b.py", "docs/x.md"]
    assert same_files.blockers("T-3", files, held, 1, ts) == {"src/a.py": ["T-1", "T-2"], "src/b.py": ["T-2"]}
    assert same_files.blockers("T-3", files, held, 2, ts) == {"src/a.py": ["T-1", "T-2"]}
    assert same_files.blockers("T-3", files, held, 3, ts) == {}
    assert same_files.blockers("T-1", ["src/a.py"], held[:1], 1, ts) == {}  # never by itself


def test_wait_text():
    one = {"src/a.py": ["T-3"]}
    assert same_files.wait_text(one, 1) == "src/a.py (T-3 has it first)"
    assert same_files.wait_text({"a": ["T-3", "T-4"]}, 2) == "a (T-3, T-4 have it first); limit 2 per file"
    assert same_files.wait_text({f: ["T-3"] for f in "abcd"}, 1) == "a (T-3 has it first), b (T-3 has it first), +2 more"
    assert same_files.clears_when(one, 1) == "when T-3 merges"
    assert same_files.clears_when({"a": ["T-4"], "b": ["T-3"]}, 1) == "when T-3, T-4 merge"


def test_a_ticket_never_waits_for_one_that_cannot_merge_without_it():
    # 1 - 2 - 3 ship together (declared one way only); 3 depends on 4
    ts = [_tk(1, ships=[2]), _tk(2, ships=[3]), _tk(3, deps=[4]), _tk(4), _tk(5)]
    assert same_files.lands_with_or_after(ts, "T-1") == {"T-2", "T-3", "T-4"}
    assert same_files.lands_with_or_after(ts, "T-3") == {"T-1", "T-2", "T-4"}
    held = [("T-1", ["a"])]
    assert [t.id for t in ts if same_files.blockers(t.id, ["a"], held, 1, ts)] == ["T-5"]


# ------------------------------------------------------------------ scheduling
def test_second_ticket_waits_until_the_first_has_merged(cfg):
    e = _engine(cfg)
    a, b, c = _planned(e, "A", "src/a.py"), _planned(e, "B", "src/a.py"), _planned(e, "C", "src/c.py")
    e.tick()
    assert {tid for _, tid in e.runner.started} == {a.id, c.id}
    for status in ("in_progress", "review", "ready_to_merge"):
        e.board.update(a.id, status=status, branch="koi/a")
        assert b.id not in _can_start(e), status
    r = _waits(e, b.id)
    assert r.text == f"src/a.py ({a.id} has it first)" and r.clears_when == f"when {a.id} merges"
    assert r.data == {"holders": [a.id], "cap": 1, "files": ["src/a.py"]}
    e.board.update(a.id, status="done")
    assert b.id in _can_start(e)


@pytest.mark.parametrize("status", ["needs_human", "paused"])
def test_a_ticket_that_waits_for_a_person_holds_nothing(cfg, status):
    e = _engine(cfg)
    _holder(e, "src/a.py", status=status)
    assert _planned(e, "B", "src/a.py").id in _can_start(e)


def test_a_ticket_with_a_branch_is_never_held(cfg):
    e = _engine(cfg)
    _holder(e, "src/a.py")
    back = _planned(e, "Back", "src/a.py", branch="koi/back")
    assert back.id in _can_start(e)


def test_ships_with_partners_start_together(cfg):
    e = _engine(cfg)
    a = _planned(e, "A", "src/a.py")
    b = _planned(e, "B", "src/a.py", ships_with=[a.id])
    c = _planned(e, "C", "src/a.py", ships_with=[b.id])
    other = _planned(e, "Other", "src/a.py")
    assert _can_start(e) == {a.id, b.id, c.id}
    assert _waits(e, other.id)


def test_union_files_and_tickets_without_touches_never_wait(cfg):
    e = _engine(cfg)
    _holder(e, "CHANGELOG.md", "src/a.py")
    free = {_planned(e, "Log", "CHANGELOG.md").id, _planned(e, "Unknown").id}
    assert free <= _can_start(e)


# ------------------------------------------------------------------ planning ahead
def test_a_blocked_plan_does_not_stop_planning(cfg):
    cfg.workflow = old_roles()
    cfg.limits.plan_ahead = 1
    e = _engine(cfg)
    h = _holder(e, "src/a.py")
    _planned(e, "Blocked", "src/a.py")
    idea, second = (e.board.create(n, priority=3) for n in ("Idea", "Second"))
    assert idea.id in _can_start(e) and second.id not in _can_start(e)
    assert ops.planning_credit(cfg, e.board.tickets()) == 1
    e.board.update(h.id, status="done")  # nothing waits for a file: as before
    assert ops.planning_credit(cfg, e.board.tickets()) == 0
    assert idea.id not in _can_start(e)


def test_planning_credit_is_capped(cfg):
    e = _engine(cfg, parallel=2)
    _holder(e, "src/a.py")
    for n in "ABC":
        _planned(e, n, "src/a.py")
    assert ops.planning_credit(cfg, e.board.tickets()) == 2


# ------------------------------------------------------------------ koi ls
def test_ls_names_the_file_even_when_the_role_is_full(repo, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    cfg = config_mod.load("demo")
    e = _engine(cfg, parallel=1)
    a, b = _planned(e, "A", "src/a.py"), _planned(e, "B", "src/a.py")
    e.tick()
    capsys.readouterr()
    assert cli.main(["-p", "demo", "--no-input", "ls"]) == 0
    row = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith(b.id))
    assert a.id in row and "src/a.py" not in row  # the table: only who holds it, in one short word
    assert cli.main(["-p", "demo", "--no-input", "ls", "--json"]) == 0
    note = next(t["note"] for t in json.loads(capsys.readouterr().out) if t["id"] == b.id)
    assert note == f"waits: src/a.py ({a.id} has it first)"
