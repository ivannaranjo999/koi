"""Damage of a diff, reports per ticket and model, and its weight in the model choice (T-390)."""

import datetime as dt
import json
import re

import pytest

from koi import fixed_values
from koi import cli, config as config_mod, damage, damage_report, modelstats, ops_cost, projects
from koi.board import Board
from koi.store import Store
from koi.views import damage as view, models as models_view

from conftest import git

CODE = "".join(f"x{i} = {i}\n" for i in range(60))
TESTS = "def test_one():\n    pass\n\n\ndef test_two():\n    pass\n"


@pytest.fixture
def diff(repo):
    """Commit files on main, change them on a branch, measure. A None content deletes the file."""
    def run(before, after, plan):
        def put(files, msg):
            for name, text in files.items():
                p = repo / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.unlink() if text is None else p.write_bytes(text if isinstance(text, bytes) else text.encode())
            git("add", "-A", cwd=repo)
            git("commit", "-q", "-m", msg, cwd=repo)
        put(before, "before")
        git("checkout", "-q", "-b", "t", cwd=repo)
        put(after, "after")
        return damage.measure(repo, "main", "refs/heads/t", plan)
    return run


def test_rewrite_outside_the_plan_is_unrelated(diff):
    d = diff({"a.py": CODE, "b.py": CODE}, {"a.py": "a\n", "b.py": "b\n"}, ["a.py"])
    assert [f.path for f in d.outside] == ["b.py"]
    assert (d.outside_lines, d.outside_removed) == (61, 60)
    assert [f.path for f in d.unrelated(40)] == ["b.py"]
    assert d.unrelated(61) == [] and d.unrelated(40, {"b.py"}) == []


def test_small_edits_new_files_docs_and_locks_are_fine(diff):
    d = diff({"b.py": CODE, "README.md": CODE, "uv.lock": CODE},
             {"b.py": CODE.replace("x1 = 1\n", ""), "new.py": CODE, "README.md": "x\n", "uv.lock": "x\n"}, ["a.py"])
    assert sorted(f.path for f in d.outside) == ["b.py", "new.py"]
    assert d.outside_removed == 1 and d.unrelated(40) == []


def test_deleted_file_and_deleted_test_count_whatever_their_size(diff):
    d = diff({"b.py": "x = 1\n", "docs/x.md": "x\n", "tests/test_b.py": TESTS},
             {"b.py": None, "docs/x.md": None, "tests/test_b.py": TESTS.split("\n\n\n")[0] + "\n"}, ["a.py"])
    assert sorted(f.path for f in d.unrelated(40)) == ["b.py", "docs/x.md", "tests/test_b.py"]
    assert d.deleted_tests == 1
    text = damage.note("T-001", d.unrelated(40))
    assert "b.py: file deleted" in text and "tests gone: test_two" in text and "removal_reason" in text


def test_without_a_plan_nothing_is_outside_but_tests_count(diff):
    d = diff({"b.py": CODE, "tests/test_b.py": TESTS}, {"b.py": None, "tests/test_b.py": None}, [])
    assert not d.planned and d.outside == [] and d.unrelated(1) == [] and d.deleted_tests == 2


def test_moved_code_and_tests_are_not_damage(diff):
    d = diff({"b.py": CODE, "tests/test_b.py": TESTS},
             {"b.py": None, "lib/b.py": CODE, "tests/test_b.py": None, "tests/unit/test_c.py": TESTS + "\nx = 1\n"},
             ["a.py"])
    assert d.deleted_tests == 0 and d.unrelated(40) == []


def test_binary_and_odd_names_do_not_break_it(diff):
    d = diff({"b ü.py": CODE, "x.bin": b"\0\xff" * 50}, {"b ü.py": b"\xff\xfe\n", "x.bin": b"\0\xfe" * 50}, ["a.py"])
    assert {f.path: f.removed for f in d.outside} == {"b ü.py": 60, "x.bin": 0}


@pytest.mark.parametrize("path,plan,want", [
    ("src/a.py", ["src/a.py"], True), ("src/a.py", ["./src/a.py (new)"], True), ("src/a.py", ["src/"], True),
    ("src/a.py", ["src"], True), ("src/a.py", ["src/*.py"], True), ("a.py", ["**/*.py"], True),
    ("tests/test_a.py", ["src/a.py"], True), ("web/a.test.js", ["web/a.js"], True),
    ("src/ab.py", ["src/a"], False), ("lib/a.py", ["src/a.py"], False), ("src/a.py", ["", " "], False)])
def test_named(path, plan, want):
    assert damage.named(path, plan) is want


def test_lost_tests_per_language():
    patch = ("diff --git a/x_test.go b/x_test.go\n-func TestGo(t *testing.T) {\n"
             "diff --git a/a.test.ts b/a.test.ts\n-  it('adds', () => {\n-  it('stays', () => {\n+  test('stays', () => {\n"
             "diff --git a/tests/r.rs b/tests/r.rs\n-#[test]\n-#[tokio::test]\n+#[test]\n"
             "diff --git a/app.py b/app.py\n-def test_connection():\n")
    lost = damage._lost_tests(patch)
    assert lost == {"x_test.go": ["TestGo"], "a.test.ts": ["'adds'"], "tests/r.rs": ["#[tokio::test]"]}


def test_reason_needs_words():
    assert damage.reason({"removal_reason": " the old\n parser is gone "}) == "the old parser is gone"
    assert damage.reason({"removal_reason": "ok"}) == damage.reason({"removal_reason": 5}) == damage.reason({}) == ""


# ------------------------------------------------------------ after the merge, per ticket and model

def merged(store, board, model, title="Job", day="2026-12-01"):
    t = board.create(title)
    board.update(t.id, status="done", merged="abc")
    rid = store.add_run(t.id, "programmer", model, complexity="medium", risk="normal")
    store.update_run(rid, status="finished", started_at=f"{day}T10:00:00+00:00", cost_usd=0.1)
    store.set_quality(rid, 1)
    store.db.execute("INSERT INTO decisions (ts, ticket_id, kind, choice, reason) VALUES (?, ?, 'merge', 'merged', '')",
                     (f"{day}T12:00:00+00:00", t.id))
    store.db.commit()
    return board.get(t.id), rid


@pytest.fixture
def env(cfg):
    board = Board.for_config(cfg)
    board.ensure()
    return cfg, Store(cfg.db_path), board


def revert(cfg, tid):
    git("commit", "-q", "--allow-empty", "-m", f'Revert "{tid}: Job (merged by koi)"', cwd=cfg.repo)


def test_bugs_point_to_a_merged_ticket(env):
    cfg, store, board = env
    a, _ = merged(store, board, "haiku")
    b, _ = merged(store, board, "sonnet")
    later, _ = merged(store, board, "sonnet", day="2099-01-01")
    one = board.create("Crash", f"Since {a.id} it crashes", kind="bug").id
    board.create("Two", f"{a.id} or {b.id}?", kind="bug")
    both = board.create("Known", f"{a.id} or {b.id}?", kind="bug", caused_by=b.id).id
    board.create("Not a bug", f"{a.id}", kind="bug", resolution="not_a_bug")
    board.create("Idea", f"like {a.id}", kind="feature")
    board.create("Before the merge", f"see {later.id}", kind="bug")
    logged = board.create("Log only", "text", kind="bug")
    board.update(logged.id, log=f"merged after {a.id}")
    found = damage_report.bugs(board.tickets(), damage_report._merge_times(store))
    assert [(x, y) for x, y, _ in found] == [(a.id, one), (b.id, both)]


def test_report_and_harm(env):
    cfg, store, board = env
    a, ra = merged(store, board, "haiku")
    b, rb = merged(store, board, "sonnet")
    c, rc = merged(store, board, "sonnet")
    revert(cfg, a.id)
    bug = board.create("Crash", f"Since {b.id}", kind="bug").id
    f = damage.FileDamage
    store.add_damage(rc, c.id, damage.Damage(True, [f("t.py", 5, 7, outside=True, tests=["test_x"])]), False, False, "")
    rep = damage_report.report(cfg, store, board.tickets())
    rows = {t["ticket"]: t for t in rep["tickets"]}
    assert (rows[a.id]["reverts"], rows[a.id]["model"], rows[b.id]["bugs"]) == (1, "haiku", [bug])
    assert (rows[c.id]["outside_lines"], rows[c.id]["deleted_tests"]) == (12, 1)
    assert rep["models"]["haiku"] == {"tickets": 1, "reverts": 1, "bugs": 0, "outside_lines": 0, "deleted_tests": 0,
                                      "sent_back": 0}
    assert rep["models"]["sonnet"]["tickets"] == 2 and rep["models"]["sonnet"]["bugs"] == 1
    assert damage_report.harm(cfg, store, board.tickets()) == {ra: 1.0, rb: 1.0, rc: 0.5}
    assert [t["ticket"] for t in damage_report.report(cfg, store, board.tickets(), {c.id})["tickets"]] == [c.id]
    text = "\n".join(view.sections(rep))
    assert "DAMAGE BY TICKET" in text and "DAMAGE BY MODEL" in text and bug in text
    assert view.sections({"tickets": [], "models": {}}) == []


def test_a_rework_run_is_only_charged_for_what_it_added(env):
    cfg, store, board = env
    t, first = merged(store, board, "haiku")
    second = store.add_run(t.id, "programmer", "opus")
    store.update_run(second, status="finished")
    f = damage.FileDamage
    store.add_damage(first, t.id, damage.Damage(True, [f("b.py", 0, 50, outside=True)]), True, True, "")
    store.add_damage(second, t.id, damage.Damage(True, [f("b.py", 0, 52, outside=True)]), False, False, "it is dead code")
    rep = damage_report.report(cfg, store, board.tickets())
    assert (rep["models"]["haiku"]["outside_lines"], rep["models"]["opus"]["outside_lines"]) == (50, 2)
    assert rep["tickets"][0]["outside_lines"] == 52 and rep["tickets"][0]["sent_back"] == 1


def test_a_redo_after_the_revert_is_not_blamed(env):
    cfg, store, board = env
    t, first = merged(store, board, "haiku")
    revert(cfg, t.id)
    redo = store.add_run(t.id, "programmer", "opus")
    store.update_run(redo, status="finished", started_at="2099-01-01T00:00:00+00:00")
    store.set_quality(redo, 1)
    assert damage_report.harm(cfg, store, board.tickets()) == {first: 1.0}


def test_unreadable_repo_says_na(env, tmp_path):
    cfg, store, board = env
    merged(store, board, "haiku")
    cfg.repo = tmp_path / "gone"
    assert damage_report.reverts(cfg) is None and damage_report.harm(cfg, store, board.tickets()) == {}


def test_reverts_on_either_branch_count_once(env):
    cfg, _, _ = env
    cfg.git.work_branch, cfg.git.release_branch = "koi/dev", "main"
    revert(cfg, "T-001")
    git("branch", "koi/dev", cwd=cfg.repo)
    revert(cfg, "T-002")
    git("checkout", "-q", "koi/dev", cwd=cfg.repo)
    revert(cfg, "T-003")
    assert sorted(tid for tid, _ in damage_report.reverts(cfg)) == ["T-001", "T-002", "T-003"]


# ------------------------------------------------------------ `koi get cost` and `koi get models`

@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def cells(out, title, first):
    """The columns of the row starting with `first` in the table under `title`, by header (single-space safe)."""
    lines = out.split(title, 1)[1].splitlines()[1:]
    split = [re.split(r"  +", ln.strip()) for ln in lines]
    return dict(zip(split[0], next(c for c in split[1:] if c[0] == first), strict=True))


def test_cost_and_models_commands_show_the_damage(proj, capsys):
    store, board = Store(proj.db_path), Board.for_config(proj)
    t, rid = merged(store, board, "haiku")
    store.update_run(rid, started_at=ops_cost.period_start("month").isoformat())
    store.add_damage(rid, t.id, damage.Damage(True, [damage.FileDamage("b.py", 5, 7, outside=True)]), False, False, "")
    revert(proj, t.id)

    assert cli.main(["get", "cost"]) == 0
    out = capsys.readouterr().out
    row = cells(out, "DAMAGE BY TICKET, WORST FIRST", t.id)
    assert (row["MODEL"], row["REVERTS"], row["LINES OUTSIDE PLAN"]) == ("haiku", "1", "12")
    assert cells(out, "DAMAGE BY MODEL", "haiku")["REVERTS"] == "1"

    assert cli.main(["get", "models", "-a"]) == 0
    out = capsys.readouterr().out
    row = cells(out, "SCORES", "programmer")
    assert (row["SUCCESS"], row["DAMAGE"]) == ("100%", "100%")
    assert cells(out, "DAMAGE BY MODEL", "haiku")["LINES OUTSIDE PLAN"] == "12"
    assert "DAMAGE BY TICKET" not in out

    for command in ("cost", "models"):
        assert cli.main(["get", command, "-o", "json"]) == 0
        d = json.loads(capsys.readouterr().out)
        assert [(x["ticket"], x["reverts"]) for x in d["damage"]["tickets"]] == [(t.id, 1)]
        assert d["damage"]["models"]["haiku"]["outside_lines"] == 12
    assert d["rows"][0]["damage"] == 1


def test_models_shows_the_damage_before_any_run_was_judged():
    rep = {"rows": [], "picks": [], "damage": {"tickets": [], "models": {"haiku": {
        "tickets": 1, "reverts": 1, "bugs": 0, "outside_lines": 0, "deleted_tests": 0, "sent_back": 0}}}}
    out = models_view.render(rep, True)
    assert out.startswith("No data yet") and cells(out, "DAMAGE BY MODEL", "haiku")["REVERTS"] == "1"


# ------------------------------------------------------------ model choice

def test_damage_changes_the_pick(env):
    _, store, _ = env
    now = dt.datetime.now(dt.timezone.utc)
    harm = {}
    for model, cost in (("haiku", 0.1), ("sonnet", 0.4)):
        for i in range(10):
            rid = store.add_run("T-001", "programmer", model, complexity="medium", risk="normal")
            store.update_run(rid, status="finished", cost_usd=cost)
            store.set_quality(rid, 1)
            if model == "haiku" and i < 3:
                harm[rid] = 1.0

    def pick(**kw):
        table = modelstats.scores(store, now, **kw)
        return modelstats.choose(table, "claude", "programmer", "medium", "normal", ["haiku", "sonnet", "opus"], 1)
    assert pick().tier == 0
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(fixed_values, "LEARN_DAMAGE_WEIGHT", 0)
        assert pick(harm=harm).tier == 0
    c = pick(harm=harm)
    assert c.tier == 1 and "sonnet 100% best" in c.reason
    s = modelstats.scores(store, now, harm=harm)[("claude", "programmer", "medium", "normal", "haiku")]
    assert s.rate == 1 and s.damage == pytest.approx(0.3, abs=0.01) and s.value == pytest.approx(0.7, abs=0.01)
    assert modelstats._rate(s) == "100% (70% after damage)"
