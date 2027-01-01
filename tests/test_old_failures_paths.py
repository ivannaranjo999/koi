"""Hotfixes, releases, test sweeps, prompts and `koi doctor` know the tests that already failed (T-638)."""

import datetime as dt
import json

import pytest

from conftest import git, settle
from engine_helpers import happy_agent, make_engine
from test_merge_old_failures import A, B, C, FakeTests, pytest_output
from test_release import _commit, _dev_setup

from koi import fixed_values, old_failures, prompts, runner_doctor, small_changes, sweep
from koi.old_failures import GREEN, Outcome
from koi.runners import OUTPUT_TAIL

MANY = [f"tests/test_old.py::test_{i}" for i in range(30)]


def project(cfg, small=True):
    cfg.commands.verify, cfg.code.small_changes = "pytest -q", small
    e = make_engine(cfg, happy_agent)
    e.told = []
    real = e.notify
    e.notify = lambda text, *a, **k: (e.told.append(text), real(text, *a, **k))
    return e


def record(e, branch):
    return json.loads(e.store.get(f"old_failures:{branch}") or "null")


# ------------------------------------------------------------------ hotfix
@pytest.fixture
def hotfix(cfg, tmp_path):
    """`run(fails)`: merge a hotfix that adds fix.py into main, which is released as v0.1.0."""
    cfg.git.auto_merge, cfg.git.release = True, "manual"
    remote = _dev_setup(cfg, tmp_path)
    assert make_engine(cfg, happy_agent).release_text() == "released v0.1.0"

    def run(fails, small=True, special=None):
        e = project(cfg, small)
        e.remote = remote
        t = e.board.create("Fix crash", hotfix=True)
        git("checkout", "-q", "-b", f"koi/{t.id}", "origin/main", cwd=cfg.repo)
        _commit(cfg.repo, {"fix.py": "x = 1\n"}, "fix")
        git("checkout", "-q", "dev", cwd=cfg.repo)
        e.board.update(t.id, status="ready_to_merge", branch=f"koi/{t.id}")
        e.tests = FakeTests(e, fails)
        e.tests.special = special or {}
        e.merge(e.board.get(t.id))
        for _ in range(4):
            settle(e)
        return e, e.board.get(t.id)
    return run


def test_a_hotfix_lands_with_old_failures(hotfix):
    e, t = hotfix({None: [A, B]})
    assert t.status == "done" and t.meta["released"] == "v0.1.1"
    assert [w for w, _ in e.tests.runs] == ["merge", "base"]
    said = "2 tests that already failed on main still fail"
    assert said in t.path.read_text() and any(said in x for x in e.told)
    main = record(e, "main")
    assert main["sha"] == git("rev-parse", "main", cwd=e.remote) and main["ids"] == [A, B]
    assert not list(e.cfg.runs_dir.glob("merge-*"))


def test_a_new_failure_stops_a_hotfix_with_the_words_of_a_merge(hotfix):
    e, t = hotfix({None: [A], "fix.py": [B]})
    assert t.status == "in_progress" and t.meta["bounces"] == 1
    assert git("tag", cwd=e.remote).split() == ["v0.1.0"]
    assert f"1 new test failure in `pytest -q` on the merged code: {B}" in t.path.read_text()
    handoff = "\n".join(p.read_text() for p in e.board.handoffs(t.id))
    assert f"New failures, to be fixed:\n- `{B}`\n" in handoff and "Already failing on main" in handoff


def test_a_person_decides_about_a_hotfix_when_koi_cannot_tell(hotfix):
    e, t = hotfix({None: [A]}, special={"base": (127, "make: not found")})
    assert t.status == "needs_human" and "already failed on main: its tests could not run" in t.path.read_text()
    assert old_failures.last(e.store.get("old_failures_not_run:main"), "pytest -q")[1].code == 127


def test_a_hotfix_of_a_normal_project_is_stopped_by_any_failure(hotfix):
    e, t = hotfix({None: [A]}, small=False)
    assert t.status == "in_progress" and "`pytest -q` failed on the merged hotfix" in t.path.read_text()
    assert len(e.tests.runs) == 1 and e.tests.kept == {} and record(e, "main") is None


# ------------------------------------------------------------------ release
@pytest.fixture
def release(cfg, tmp_path):
    remote = _dev_setup(cfg, tmp_path)  # dev has one more file than main: f.py

    def make(fails, small=True, special=None):
        e = project(cfg, small)
        e.remote, e.tests = remote, FakeTests(e, fails)
        e.tests.special = special or {}
        return e
    return make


def test_a_release_with_old_failures_comes_out(release):
    e = release({None: [A]})
    assert e.release_text() == "released v0.1.0" and [w for w, _ in e.tests.runs] == ["merge", "base"]
    assert any("(1 test that already failed on main still fails)" in x for x in e.told)
    for branch in ("main", "dev"):  # both tips are known now
        assert record(e, branch)["sha"] == git("rev-parse", branch, cwd=e.remote) and record(e, branch)["ids"] == [A]
    git("checkout", "-q", "dev", cwd=e.cfg.repo)
    log = (e.cfg.repo / "CHANGELOG.md").read_text().replace("## Unreleased\n", "## Unreleased\n\n- Add g.py\n", 1)
    _commit(e.cfg.repo, {"g.py": "g = 1\n", "CHANGELOG.md": log}, "more")
    git("push", "-q", "origin", "dev", cwd=e.cfg.repo)
    assert e.release_text().startswith("released") and e.tests.count("base") == 1
    assert not list(e.cfg.runs_dir.glob("release-*"))


@pytest.mark.parametrize("fails, special, why", [
    ({None: [A], "f.py": [B]}, {}, f"1 new test failure in `pytest -q` on the merged code: {B}; nothing was published"),
    ({None: [A]}, {"base": (124, "")}, "cannot tell whether they already failed on main: its tests timed out"),
    ({None: [A]}, {"base": (126, "denied")}, "its tests could not run (exit code 126)"),
    ({None: [A]}, {"merge": (3, pytest_output([A]))}, "exit code 3 instead of 1"),
    ({None: [A]}, {"merge": (127, "pytest: not found")}, "`pytest -q` failed on the release (exit 127)"),
    ({"f.py": [B]}, {}, "`pytest -q` failed on the release (exit 1)"),
])
def test_what_stops_a_release(release, fails, special, why):
    e = release(fails, special=special)
    assert why in e.release_text() and not git("tag", cwd=e.remote)
    assert not e.cfg.release_lock_path.exists() and not list(e.cfg.runs_dir.glob("release-*"))


def test_an_automatic_release_tests_the_release_branch_in_the_background(release):
    e = release({None: [A]})
    e._auto_released(lambda: e._start_release("test"), "test")
    assert e._release_job
    settle(e)
    assert git("tag", cwd=e.remote).split() == ["v0.1.0"] and e.tests.count("base") == 1


def test_a_release_of_a_normal_project_is_stopped_by_any_failure(release):
    e = release({None: [A]}, small=False)
    assert "`pytest -q` failed on the release (exit 1)" in e.release_text()
    assert len(e.tests.runs) == 1 and e.tests.kept == {}


# ------------------------------------------------------------------ sweep
def sweeping(cfg, fails, ideas=True, small=True):
    cfg.sweep.enabled, cfg.auto_ideas.enabled = True, ideas
    e = project(cfg, small)
    e.store.set("paused", "1")
    e.tests = FakeTests(e, fails)
    return e


def sweep_again(e, **changes):
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=100)).isoformat()
    e.store.db.execute("UPDATE sweeps SET ts = ?", (old,))
    e.store.db.commit()
    e._sweeps()
    settle(e)
    return e.board.tickets()


def long_output(names):  # far more than a runner keeps by itself
    return "".join(f"FAILED {n} - {'x' * 1000}\n" for n in names) + f"{len(names)} failed in 1.00s\n"


@pytest.mark.parametrize("output", [pytest_output, long_output])
def test_the_first_sweep_only_records_and_later_only_the_new_failure_is_filed(cfg, output):
    e = sweeping(cfg, {None: MANY})
    e.tests.output = output
    branch = cfg.git.work_branch
    assert sweep_again(e) == [] and record(e, branch)["ids"] == MANY
    assert record(e, branch)["sha"] == git("rev-parse", branch, cwd=cfg.repo)
    assert any("30 tests failed in the first sweep" in r["message"] for r in e.store.events(100, kinds=["sweep"]))
    e.tests.fails = {None: [*MANY, B]}
    (t,) = sweep_again(e)
    assert B in t.body and "Failing tests:\n- `" + B + "`\n\n" in t.body and t.body.count("idea-id:") == 1
    assert sweep_again(e)[1:] == []  # it is known now


def test_a_failure_from_before_the_ideas_were_turned_on_is_old(cfg):
    e = sweeping(cfg, {None: [A]}, ideas=False)
    sweep_again(e)
    e.tests.fails = {None: [A, B]}
    assert sweep_again(e) == []
    cfg.auto_ideas.enabled = True
    assert sweep_again(e) == []
    e.tests.fails = {None: [A]}
    sweep_again(e)
    e.tests.fails = {None: [A, B]}  # it was fixed and came back: new
    assert len(sweep_again(e)) == 1


def test_a_new_failure_over_the_limit_is_filed_by_a_later_sweep(cfg, monkeypatch):
    e = sweeping(cfg, {None: [A]})
    sweep_again(e)
    limit = fixed_values.IDEAS_MAX_OPEN
    monkeypatch.setattr(fixed_values, "IDEAS_MAX_OPEN", 0)
    e.tests.fails = {None: [A, B]}
    assert sweep_again(e) == []
    monkeypatch.setattr(fixed_values, "IDEAS_MAX_OPEN", limit)
    (t,) = sweep_again(e)
    assert B in t.body and f"- `{A}`" not in t.body and not e.store.get(f"old_failures_unfiled:{cfg.git.work_branch}")


def test_a_failure_after_a_green_sweep_is_new(cfg):
    e = sweeping(cfg, {})
    assert sweep_again(e) == [] and record(e, cfg.git.work_branch)["code"] == 0
    e.tests.fails = {None: [C]}
    assert len(sweep_again(e)) == 1


def test_a_command_that_does_not_start_files_nothing_and_keeps_the_record(cfg):
    e = sweeping(cfg, {None: [A]})
    sweep_again(e)
    e.tests.special = {"merge": (127, "pytest: not found")}
    assert sweep_again(e) == [] and record(e, cfg.git.work_branch)["ids"] == [A]
    e.tests.special = {}
    assert e.store.get(f"old_failures_not_run:{cfg.git.work_branch}")
    sweep_again(e)
    assert not e.store.get(f"old_failures_not_run:{cfg.git.work_branch}")


def test_a_merge_uses_the_record_of_a_sweep(cfg):
    e = sweeping(cfg, {None: [A]})
    sweep_again(e)
    assert e._old_failures(git("rev-parse", cfg.git.work_branch, cwd=cfg.repo)).ids == [A]


def test_the_sweep_of_a_normal_project_files_everything_at_once(cfg):
    e = sweeping(cfg, {None: [A, B]}, small=False)
    (t,) = sweep_again(e)
    assert A in t.body and B in t.body and e.tests.kept == {} and record(e, cfg.git.work_branch) is None


def test_what_a_sweep_says_about_the_branch():
    two = Outcome(1, ["a", "b"])
    assert old_failures.settled(two, False, ["b"]).ids == ["a"]
    assert old_failures.settled(two, True, ["a", "b"]) == GREEN
    assert old_failures.settled(Outcome(1, ["a"], stopped=True), True, ["a"]) is None  # the rest never ran
    assert old_failures.added(GREEN, Outcome(2)).new and not old_failures.added(two, GREEN).new


def test_too_many_failures_for_one_command_line_rerun_the_whole_command():
    ids = [f"tests/test_x.py::test_{i}" for i in range(9000)]
    assert sweep.rerun_command("pytest -q", ids) == "pytest -q" and OUTPUT_TAIL < sweep.MAX_COMMAND < 128 * 1024


# ------------------------------------------------------------------ prompt
def prompt_of(e, role, tid=None):
    seen = {}

    def script(r, spec):
        ctx = spec.workdir / "ctx"
        listing = ctx / "old-failures.md"
        seen.update(prompt=(ctx / "prompt.md").read_text(), listing=listing.read_text() if listing.exists() else None)
        if r != "reviewer":  # there is no change to review here
            happy_agent(r, spec)
    e.runner.script = script
    t = e.board.create("Work", status="in_progress") if tid is None else e.board.get(tid)
    e.start_run(t, role)
    return seen


@pytest.mark.parametrize("role", ["builder", "uiux", "reviewer"])
def test_the_prompt_names_old_failures_and_a_file_has_them_all(cfg, role):
    e = project(cfg)
    e._save_failures("a" * 40, Outcome(1, MANY))
    seen = prompt_of(e, role)
    line = next(x for x in seen["prompt"].splitlines() if x.startswith("- Old failures: "))
    assert "30 tests failed on" in line and "aaaaaaaa" in line and MANY[0] in line and "and 25 more" in line
    assert MANY[7] not in line and "do not fix them unless the ticket asks" in line and "/ctx/old-failures.md" in line
    assert all(f"- `{n}`\n" in seen["listing"] for n in MANY)


@pytest.mark.parametrize("small, outcome", [(True, None), (True, GREEN), (False, Outcome(1, [A]))])
def test_no_old_failures_no_line(cfg, small, outcome):
    e = project(cfg)
    if outcome:
        e._save_failures("a" * 40, outcome)
    cfg.code.small_changes = small
    seen = prompt_of(e, "builder")
    assert "Old failures" not in seen["prompt"] and "old-failures" not in seen["prompt"] and seen["listing"] is None


def test_a_hotfix_is_told_about_the_release_branch(cfg, tmp_path):
    _dev_setup(cfg, tmp_path)
    e = project(cfg)
    e._save_failures("a" * 40, Outcome(1, [A]))
    e._save_failures("b" * 40, Outcome(1, [B]), "main")
    t = e.board.create("Fix", status="in_progress", hotfix=True)
    text = prompt_of(e, "builder", t.id)["prompt"]
    assert f"1 test failed on main (bbbbbbbb) before this ticket: {B}." in text and A not in text


def test_the_block_changes_by_one_line_only():
    for role in ("builder", "reviewer"):
        plain = small_changes.prompt_block(None, role)
        assert small_changes.prompt_block(None, role, "- X").replace("- X\n", "") == plain
        assert prompts.user_prompt(role, "T-1", "/w", [], False, None, False, small_changes=plain).count(plain) == 1


# ------------------------------------------------------------------ doctor
def checks(cfg):
    return [(c.name, c.ok, c.required, c.detail) for c in runner_doctor.check_ci(cfg)]


def test_doctor_tells_failing_tests_from_a_command_that_does_not_start(cfg):
    e = project(cfg)
    before = checks(cfg)
    assert before[0][0] == "verify command"
    e._save_failures("a" * 40, Outcome(1, MANY))
    name, ok, _, detail = checks(cfg)[1]
    assert (name, ok) == ("old failures", True) and "30 tests failed on" in detail and "aaaaaaaa" in detail
    e._note_not_run(cfg.git.work_branch, "b" * 40, 127, "pytest -q")
    name, ok, required, detail = checks(cfg)[1]
    assert (name, ok, required) == ("test command", False, False)
    assert "does not start" in detail and "bbbbbbbb, exit 127" in detail and "30 tests" not in detail
    cfg.commands.verify = "make test"  # nothing is known about another command
    assert len(checks(cfg)) == len(before)
    cfg.commands.verify, cfg.code.small_changes = "pytest -q", False
    assert checks(cfg) == before
