"""The routine `ci_results`: failing tests on the git host become one Needs you item and one bug (T-591)."""
import datetime as dt
import json
from types import SimpleNamespace

import pytest
from engine_helpers import make_engine

from koi import ci, ci_host, ci_results, ci_results_doctor, fixed_values, needs, routines
from koi.ci_host import Failure, HostError, Run

CI = ".github/workflows/ci.yml"
T0 = dt.datetime(2026, 12, 28, 10, tzinfo=dt.timezone.utc)


class Host:
    name = "GitHub"

    def __init__(self):
        self.all, self.error, self.asked = [], None, 0

    def runs(self, sha=""):
        self.asked += 1
        if self.error:
            raise self.error
        return [r for r in self.all if not sha or r.sha == sha]

    def failure(self, run):
        return Failure("pytest (3.11)", "Run pytest", run.url, ["tests/test_a.py::test_x"])


class World:
    """An engine, a fake host and a clock. `push` = koi pushed and the host answered with `state`."""

    def __init__(self, cfg, monkeypatch):
        self.cfg, self.host, self.now, self.n = cfg, Host(), T0, 0
        flow = cfg.repo / CI
        flow.parent.mkdir(parents=True)
        flow.write_text("jobs: {t: {steps: [{run: pytest -q}]}}\n")
        cfg.git.work_branch, cfg.commands.verify = "dev", "pytest -q"
        monkeypatch.setattr(ci_host, "host_for", lambda repo, remote, token: self.host)
        monkeypatch.setattr(ci_results, "utcnow", lambda: self.now)
        self.restart()

    def restart(self):
        self.engine = make_engine(self.cfg, None)
        self.store = self.engine.store

    def tick(self, minutes=11):
        self.now += dt.timedelta(minutes=minutes)
        self.engine.ci_watch_tick()
        for t in list(getattr(self.engine._ci_pool, "_threads", [])):
            t.join(5)
        self.engine.ci_watch_tick()

    def note(self, line="work"):
        self.n += 1
        sha = f"{self.n:08x}" * 5
        self.engine.note_ci_push(line, sha, ["dev"] if line == "work" else ["main", f"v{self.n}"], True)
        return sha

    def answer(self, sha, state, ref="dev", workflow=CI):
        self.host.all = [r for r in self.host.all if r.sha != sha]
        self.host.all.insert(0, Run(self.n, sha, ref, workflow, state, f"https://github.com/o/r/runs/{self.n}",
                                    self.now.isoformat()))

    def push(self, state, line="work"):
        sha = self.note(line)
        self.answer(sha, state, "dev" if line == "work" else "main")
        self.tick()
        return sha

    @property
    def item(self):
        return ci_results.item(self.store)

    @property
    def bugs(self):
        return [t for t in self.engine.board.tickets() if "source: ci_results" in t.body]

    def notices(self):
        return [r["message"] for r in self.store.events_of_kind("notice")]


@pytest.fixture
def world(cfg, monkeypatch):
    return World(cfg, monkeypatch)


def test_passes_and_one_failure_say_nothing(world):
    for state in ("passed", "failed", "passed", "failed"):
        world.push(state)
        assert world.item is None
    assert not world.bugs and not world.notices()


def test_a_series_is_one_item_and_one_bug_until_the_tests_pass(world):
    world.push("passed")
    first = world.now
    world.push("failed")
    world.push("failed")
    item = world.item
    assert "dev since 2026-12-28T10:11+00:00" in item["what"] and first.isoformat().startswith("2026-12-28T10:11")
    assert "job pytest (3.11), step Run pytest" in item["what"] and item["url"].endswith("/runs/3")
    world.push("failed")
    assert world.item["url"].endswith("/runs/4") and "10:11" in world.item["what"]  # updated, same start
    [bug] = world.bugs
    assert bug.meta["kind"] == "bug" and bug.id in world.item["why"]
    assert "tests/test_a.py::test_x" in bug.body and "`pytest -q`) passed on the same commit" in bug.body
    assert len(world.notices()) == 1
    [row] = [n for n in needs.items(world.cfg, world.store, world.engine.board.tickets()) if n.kind == "tests"]
    assert row.command == "koi describe todo TESTS host" and needs.todo(row)
    world.push("passed")
    assert world.item is None
    world.push("failed")
    world.push("failed")
    assert len(world.bugs) == 2  # a new series


def test_a_restart_repeats_nothing(world):
    world.push("failed")
    world.push("failed")
    world.restart()
    world.tick(70)
    assert world.item and len(world.bugs) == 1 and len(world.notices()) == 1
    # killed after the bug was filed, before koi noted its id
    state = ci_results.load(world.store)
    bug = state["series"].pop("ticket")
    ci_results.save(world.store, state)
    world.restart()
    world.tick(70)
    assert len(world.bugs) == 1 and ci_results.load(world.store)["series"]["ticket"] == bug


def test_a_release_counts_at_once_and_its_repeat_can_close_it(world):
    sha = world.push("failed", "release")
    assert "release v1 (main)" in world.item["what"]
    world.push("passed")  # the work branch says nothing about the release
    assert world.item
    world.answer(sha, "running", "main")
    world.tick(70)
    assert world.item  # still the same series while somebody runs it again
    world.answer(sha, "passed", "main")
    world.tick(70)
    assert world.item is None and len(world.bugs) == 1


def test_cancelled_and_missing_runs_do_not_count(world):
    world.push("failed")
    world.push("ignored")
    world.note()  # the host has no run for it
    world.tick(40)
    assert world.item is None
    world.push("failed")
    assert world.item  # and they do not end a series either


def test_a_result_that_is_not_there_yet_is_read_later(world):
    world.push("failed")
    sha = world.push("running")
    assert world.item is None
    world.answer(sha, "failed")
    world.tick(1)
    assert world.item is None  # not asked every turn
    world.tick()
    assert world.item


def test_another_workflow_or_branch_is_not_the_projects_tests(world):
    for ref, flow in (("feature", CI), ("dev", ".github/workflows/pages.yml")) * 2:
        world.answer(world.note(), "failed", ref, flow)
        world.tick(40)
    assert world.item is None


def test_the_request_limit_is_respected(world):
    world.host.error = HostError("limit", "request limit reached", T0 + dt.timedelta(hours=2))
    world.push("failed")
    world.push("failed")
    world.tick(30)
    assert world.host.asked == 1 and world.item is None  # also a new push does not ask earlier
    world.host.error = None
    world.tick(70)
    assert world.item and len(world.bugs) == 1


def test_no_access_is_only_said_in_doctor(world, monkeypatch):
    monkeypatch.setattr("koi.gitremote.github_slug", lambda repo, remote: "o/r")
    world.host.error = HostError("access", "GitHub refused to show the test results (404)")
    world.push("failed")
    [line] = ci_results_doctor.doctor_lines(world.cfg)
    assert "no GITHUB_TOKEN" in line and "Actions: read" in line
    world.cfg.secrets["GITHUB_TOKEN"] = "s3cret"
    world.tick(70)
    [line] = ci_results_doctor.doctor_lines(world.cfg)
    assert "has no right" in line and "s3cret" not in line + json.dumps(ci_results.load(world.store))
    assert world.item is None and not world.bugs and not world.notices()
    assert not (world.store.get("outcome:ci_results") and json.loads(world.store.get("outcome:ci_results"))["n"])
    world.host.error = None
    world.tick(70)
    assert "failed (pushed" in ci_results_doctor.doctor_lines(world.cfg)[0]


def test_without_workflow_or_remote_nothing_happens(world, monkeypatch):
    (world.cfg.repo / CI).unlink()
    world.push("failed")
    world.push("failed")
    assert world.host.asked == 0 and world.item is None
    assert ci_results_doctor.doctor_lines(world.cfg) == []


def test_a_person_can_dismiss_it(world):
    world.push("failed")
    world.push("failed")
    assert ci_results.dismiss(world.store) and world.item is None
    world.push("failed")
    assert world.item is None and not ci_results.dismiss(world.store)
    for state in ("passed", "failed", "failed"):
        world.push(state)
    assert world.item


def test_a_full_idea_list_delays_the_bug_not_the_item(world, monkeypatch):
    monkeypatch.setattr(fixed_values, "IDEAS_MAX_OPEN", 0)
    world.push("failed")
    world.push("failed")
    assert world.item and not world.bugs
    monkeypatch.setattr(fixed_values, "IDEAS_MAX_OPEN", 5)
    world.tick(70)
    assert len(world.bugs) == 1 and len(world.notices()) == 1


def test_an_error_is_told_and_does_not_stop_the_loop(world, monkeypatch):
    monkeypatch.setattr(ci, "test_workflows", lambda repo: 1 / 0)
    world.push("failed")
    row = next(r for r in routines.overview(world.engine) if r["name"] == "ci_results")
    assert row["chip"] == "failing" and "ZeroDivisionError" in row["last_error"]


def test_the_routine_can_be_run_by_hand(world):
    world.push("passed")
    asked = world.host.asked
    assert "queued" in routines.run(world.engine, "ci_results")
    world.tick(1)
    assert world.host.asked == asked + 1
    row = next(r for r in routines.overview(world.engine) if r["name"] == "ci_results")
    assert "dev 00000001 passed" in row["last_result"]


def test_a_release_is_noted_on_both_branches(world):
    rec = {"commit": "c" * 40, "tag": "v1", "branches": ["main", "dev"], "remote": "origin"}
    world.engine._note_published(rec)
    world.engine._note_published(rec)  # finished again after a crash
    world.engine._note_published({**rec, "commit": "d" * 40, "remote": None})
    state = ci_results.load(world.store)
    ci_results.take_pushes(world.store, state)
    assert [(c["line"], c["refs"]) for c in sorted(state["commits"], key=lambda c: c["line"])] == [
        ("release", ["main", "v1"]), ("work", ["dev"])]
    assert not world.store.state_prefix(ci_results.PUSH_PREFIX)


def test_todo_shows_and_dismisses_the_row(world, monkeypatch, capsys):
    from koi import cli
    from koi.commands import tests_todo, todo_cmd
    world.push("failed")
    world.push("failed")
    monkeypatch.setattr(cli, "_cfg", lambda args: world.cfg)
    args = lambda action, item="host": SimpleNamespace(action=action, id="tests", action_id=item)  # noqa: E731
    assert todo_cmd._one(args("show")) == 0
    assert "tests/test_a.py::test_x" in capsys.readouterr().out
    assert tests_todo.run(args("show", "x")) == 1 and tests_todo.run(args("approve")) == 1
    assert tests_todo.run(args("dismiss")) == 0
    assert capsys.readouterr().out == ci_results.dismissed_text() + "\n"
    assert tests_todo.run(args("dismiss")) == 1


def test_a_real_merge_and_release_are_watched(cfg, tmp_path):
    from engine_helpers import happy_agent, run_until_quiet
    from test_autonomy import _with_remote
    _with_remote(cfg, tmp_path)
    cfg.git.release = "manual"
    e = make_engine(cfg, happy_agent)
    e.board.create("Ship it")
    run_until_quiet(e)

    def shas(line):
        return [c["sha"] for c in ci_results.of_line(state, line)]

    # the remote is no GitHub: koi forgets the pushes when they are due, so look before that
    state = ci_results.load(e.store)
    ci_results.take_pushes(e.store, state)
    from koi import gitops
    merged = gitops.git("rev-parse", "main", cwd=tmp_path / "remote.git")
    assert shas("work") == [merged] and shas("release") == []
    e.release()
    state = ci_results.load(e.store)
    ci_results.take_pushes(e.store, state)
    released = gitops.git("rev-parse", "main", cwd=tmp_path / "remote.git")
    assert shas("release") == [released] and set(shas("work")) == {merged, released}  # one commit when the release adds none
    e.store.set(ci_results.ASKED_KEY, "1")
    e.ci_watch_tick()
    assert ci_results.load(e.store)["commits"] == []


def test_the_dashboard_shows_and_dismisses_it(world, monkeypatch):
    from koi import config as config_mod
    from koi.web import api_activity, common
    monkeypatch.setattr(config_mod, "projects", lambda: ["p"])
    monkeypatch.setattr(common, "load_project", lambda name: world.cfg)
    world.push("failed", "release")
    [row] = [a for a in api_activity.actions_view()["actions"] if a["kind"] == "tests"]
    assert (row["ticket"], row["id"]) == ("TESTS", "host") and row["url"].startswith("https://github.com/")
    assert "failed run" in row["blocks_line"]
    done = api_activity.resolve_action("TESTS", "host", {"project": "p"})
    assert done["ok"] and done["message"] == ci_results.dismissed_text()
    assert not [a for a in api_activity.actions_view()["actions"] if a["kind"] == "tests"]
