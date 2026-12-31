"""The weekly architecture review through the engine, with a fake architect (T-474)."""

import datetime as dt
import json
import re

import pytest

from koi import fixed_values
from koi import arch_review, needs, role_defaults, routines
from koi.workflow import preset
from workflows import planner_roles

from conftest import git, write_result
from engine_helpers import FixedBudget, make_engine

TWIN = '''def {name}(value):
    """Seconds as text."""
    minutes, seconds = divmod(int(value), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{{hours}}h {{minutes}}m"
    if minutes:
        return f"{{minutes}}m {{seconds}}s"
    return f"{{seconds}}s"
'''


def iso(days):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat(timespec="seconds")


def commit(repo, name, text):
    (repo / name).write_text(text)
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", f"add {name}", cwd=repo)


@pytest.fixture
def twins(cfg):
    commit(cfg.repo, "clock.py", TWIN.format(name="format_time"))
    commit(cfg.repo, "report.py", TWIN.format(name="time_text"))
    return cfg


class Architect:
    """Writes `tickets` (texts) or, by default, one ticket made from the scan it was given."""

    def __init__(self, tickets=None, result=None):
        self.tickets, self.result, self.specs, self.scan = tickets, result or {}, [], ""

    def __call__(self, role, spec):
        assert role == "architect", role
        self.specs.append(spec)
        self.scan = (spec.workdir / "ctx" / "architecture.md").read_text()
        texts = self.tickets
        if texts is None:
            pair = re.search(r"- `(\w+)` \(([\w.]+):\d+\) and `(\w+)` \(([\w.]+):\d+\)", self.scan)
            a, pa, b, pb = pair.groups()
            texts = [f"---\ntitle: One of {a} and {b}\ntouches: [{pa}, {pb}]\n---\n## Findings\n`{a}` and `{b}`\n"]
        for i, text in enumerate(texts, 1):
            (spec.workdir / "out" / "tickets" / f"{i:02d}-cleanup.md").write_text(text)
        write_result(spec, {"status": "success", "summary": "looked at it all", **self.result})


def engine(cfg, agent=None, budget=None):
    return make_engine(cfg, agent or Architect(), budget)


def once(e):
    """File the review by hand, start it and process its result, without starting what it filed."""
    msg = e.architecture_review()
    t = next(x for x in e.board.tickets() if arch_review.is_review(x))
    e.start_run(t, e.role_for(t))
    e.check_runs()
    return msg, e.board.get(t.id)


def row(e):
    return next(r for r in routines.overview(e) if r["name"] == arch_review.NAME)


def children(e, t):
    return e.board.children(t.id)


# ---------------------------------------------------------------- filing
def test_the_first_review_is_a_week_after_koi_first_could_run_it(twins):
    e = engine(twins, budget=FixedBudget(allowed=0))
    e.store.set("routines_since", iso(300))  # an old project that just got the update
    e.tick()
    assert e.board.tickets() == []
    r = row(e)
    assert r["enabled"] and r["runnable"] and r["chip"] == "ok" and r["last_run"] is None
    assert r["next_run"] > iso(-6.9)
    e.store.set(arch_review.SINCE_KEY, iso(7.1))
    e.tick()
    e.tick()
    (t,) = e.board.tickets()  # the second tick files nothing more
    assert (t.title, t.kind, t.priority, t.requested_by, t.status) == \
        ("Weekly architecture review", "chore", 3, "koi", "backlog")
    assert t.meta["review"] == "architecture" and {"clock.py", "report.py"} <= set(t.touches)
    assert row(e)["last_result"] == f"filed {t.id}" and row(e)["chip"] == "ok"


def test_by_hand_ignores_the_week_but_not_the_skips(twins):
    e = engine(twins)
    assert routines.run(e, "architecture_review") == "architecture review: filed T-1"
    assert "T-1" in routines.run(e, "architecture_review") and len(e.board.tickets()) == 1
    r = row(e)
    assert r["last_result"].startswith("nothing filed: T-1") and r["last_ok"] and r["chip"] == "ok"
    assert e.store.get("outcome:architecture_review") is None  # a skip is not a bad outcome
    assert [h["message"] for h in routines.history(e, "architecture_review")][0].startswith("nothing filed")


def test_off(twins):
    twins.architecture_review.enabled = False
    e = engine(twins)
    e.store.set(arch_review.SINCE_KEY, iso(30))
    e.tick()
    assert "architecture_review.enabled is false" in routines.run(e, "architecture_review")
    assert e.board.tickets() == []
    assert row(e)["chip"] == "off" and row(e)["reason"] == "off: architecture_review.enabled is false"


def test_nothing_changed_since_the_last_review(twins):
    e = engine(twins)
    once(e)
    for c in e.board.tickets():
        e.board.update(c.id, status="done")
    assert e.architecture_review() == "architecture review: nothing filed: no code file changed since the last review"
    commit(twins.repo, "README.md", "docs only\n")
    assert "no code file changed" in e.architecture_review()
    commit(twins.repo, "new.py", "x = 1\n")
    assert "filed" in e.architecture_review()
    assert e.board.tickets()[-1].touches == ["new.py"]  # only what changed since


def close_all(e):
    for c in e.board.tickets():
        e.board.update(c.id, status="done")


def test_a_repository_without_a_remote_skips_the_next_week(twins):
    assert git("remote", cwd=twins.repo).strip() == ""
    agent = Architect()
    e = engine(twins, agent)
    once(e)
    assert "format_time" in agent.scan
    assert e.store.get(arch_review.SHA_KEY) == git("rev-parse", "refs/heads/main", cwd=twins.repo).strip()
    close_all(e)
    before = len(e.board.tickets())
    routines.report(e, arch_review.NAME, True, "filed", kind="ok")
    state = routines.load_state(e, arch_review.NAME)
    state["last_run"] = iso(8)
    e.store.set(routines._key(arch_review.NAME), json.dumps(state))
    e._architecture_review_safe()
    assert len(e.board.tickets()) == before
    assert row(e)["last_result"] == "nothing filed: no code file changed since the last review"


@pytest.mark.parametrize("remote", [False, True])
def test_the_review_looks_at_the_work_branch_not_the_release_branch(cfg, tmp_path, remote):
    """The twins are only on the work branch: the scan and the stored commit must be that branch's."""
    cfg.git.work_branch = "koi/dev"
    git("checkout", "-q", "-b", "koi/dev", cwd=cfg.repo)
    commit(cfg.repo, "clock.py", TWIN.format(name="format_time"))
    commit(cfg.repo, "report.py", TWIN.format(name="time_text"))
    tip = git("rev-parse", "HEAD", cwd=cfg.repo).strip()
    git("checkout", "-q", "main", cwd=cfg.repo)
    if remote:
        git("init", "-q", "--bare", str(tmp_path / "origin.git"), cwd=cfg.repo)
        git("remote", "add", "origin", str(tmp_path / "origin.git"), cwd=cfg.repo)
        git("push", "-q", "origin", "main", "koi/dev", cwd=cfg.repo)
    assert git("rev-parse", "main", cwd=cfg.repo).strip() != tip
    agent = Architect()
    e = engine(cfg, agent)
    once(e)
    assert "format_time" in agent.scan and "time_text" in agent.scan
    assert e.store.get(arch_review.SHA_KEY) == tip
    close_all(e)
    assert "no code file changed" in e.architecture_review()


def test_a_lost_commit_counts_as_no_review_yet(twins):
    e = engine(twins)
    e.store.set(arch_review.SHA_KEY, "0" * 40)
    assert "filed" in e.architecture_review()


def test_without_the_repository_it_is_queued_for_the_running_koi(twins, tmp_path, monkeypatch):
    e = engine(twins, budget=FixedBudget(allowed=0))
    repo = twins.repo
    monkeypatch.setattr(twins, "repo", tmp_path / "not-mounted")
    assert "queued" in e.architecture_review() and e.board.tickets() == []
    monkeypatch.setattr(twins, "repo", repo)
    e.tick()
    e.tick()
    assert len(e.board.tickets()) == 1


def test_a_project_koi_never_started_has_no_work_branch_yet(twins):
    twins.git.work_branch = "koi/dev"
    assert engine(twins).architecture_review() == "architecture review: filed T-1"


def test_a_failure_never_breaks_the_tick(twins, monkeypatch):
    e = engine(twins)
    e.store.set(arch_review.SINCE_KEY, iso(8))
    monkeypatch.setattr("koi.archscan.changed", lambda *a: 1 / 0)
    e._architecture_review_safe()
    assert row(e)["chip"] == "failing" and "ZeroDivisionError" in row(e)["last_error"]


# ---------------------------------------------------------------- the run and its result
@pytest.mark.parametrize("name", ["default", "old roles"])
def test_end_to_end_one_cleanup_ticket_names_both_functions(twins, name):
    twins.workflow = preset(name) if name == "default" else planner_roles()
    agent = Architect()
    e = engine(twins, agent, FixedBudget(allowed=1))
    e.store.set(arch_review.SINCE_KEY, iso(8))
    e._architecture_review_safe()
    e.schedule()
    e.check_runs()
    assert "format_time" in agent.scan and "time_text" in agent.scan
    review, fix = e.board.tickets()
    assert review.status == "split" and fix.meta["parent"] == review.id
    assert (fix.kind, fix.priority, fix.status, fix.requested_by) == ("chore", 3, "planned", "koi")
    assert "format_time" in fix.body and "time_text" in fix.body and sorted(fix.touches) == ["clock.py", "report.py"]
    assert "review" not in fix.meta and fix.origin != "backlog"
    assert e.role_for(fix) == "builder"  # built, never planned or split again
    assert e.store.get(arch_review.SHA_KEY) == git("rev-parse", "HEAD", cwd=twins.repo).strip()
    assert review.meta.get("branch") is None


def test_the_run_uses_the_large_tier_its_own_prompt_and_read_only_tools(twins):
    agent = Architect(tickets=[])
    e = engine(twins, agent)
    once(e)
    (spec,) = agent.specs
    assert spec.model == twins.models.large and role_defaults.turns("architect") == 60
    assert f"Edit(/{spec.workdir}/out/**)" in spec.tools and not {"Edit", "Write", "Bash"} & set(spec.tools)
    prompt = (spec.workdir / "ctx" / "prompt.md").read_text()
    assert "ctx/architecture.md" in prompt and "out/tickets/01-cleanup.md" in prompt and "read-only for you" in prompt
    assert "# Role: architect" in (spec.workdir / "ctx" / "system.md").read_text()


def test_the_usage_gate_holds_the_review(twins):
    e = engine(twins, budget=FixedBudget(allowed=0))
    e.architecture_review()
    e.schedule()
    assert e.store.active_runs() == [] and e.board.get("T-1").status == "backlog"


def test_the_ticket_budget_stops_the_review(twins):
    budget = FixedBudget()
    budget.ticket_over_budget = lambda tid: True
    e = engine(twins, budget=budget)
    e.architecture_review()
    e.schedule()
    assert e.store.active_runs() == [] and e.board.get("T-1").status == "needs_human"


def test_two_files_still_give_one_ticket(twins):
    e = engine(twins, Architect(["---\ntitle: A\n---\nfirst\n", "---\ntitle: B\n---\nsecond\n"]))
    _, t = once(e)
    (fix,) = children(e, t)
    assert fix.title == "A" and "first" in fix.body and "### B" in fix.body and "second" in fix.body
    assert any("further findings" in h["message"] for h in routines.history(e, arch_review.NAME))


def test_no_file_ends_the_review_as_done(twins):
    e = engine(twins, Architect([]))
    _, t = once(e)
    assert t.status == "done" and "looked at it all" in t.body and children(e, t) == []
    assert e.store.get(arch_review.SHA_KEY)


def test_a_bug_with_a_reason_gets_priority_2(twins):
    e = engine(twins, Architect(["---\ntitle: A\nkind: bug\npriority_reason: two totals differ\n---\nx\n"]))
    e.architecture_review()
    e.board.update("T-1", priority=1)  # a person wants the review soon: that says nothing about the cleanup
    e.start_run(e.board.get("T-1"), "architect")
    e.check_runs()
    (fix,) = children(e, e.board.get("T-1"))
    assert (fix.kind, fix.priority) == ("bug", 2)


def test_a_failed_review_is_retried_then_waits_for_a_person_and_keeps_the_old_commit(twins):
    e = engine(twins, Architect([], {"status": "failed", "summary": "boom"}))
    _, t = once(e)
    assert t.status == "backlog" and t.meta["attempts"] == 1
    for _ in range(fixed_values.MAX_ATTEMPTS - 1):
        e.start_run(e.board.get(t.id), "architect")
        e.check_runs()
    assert e.board.get(t.id).status == "needs_human" and e.board.get(t.id).meta["return_to"] == "backlog"
    assert e.store.get(arch_review.SHA_KEY) is None


def test_an_unreadable_ticket_file_fails_the_run(twins):
    e = engine(twins, Architect(["---\ntitle: [\n---\nx\n"]))
    _, t = once(e)
    assert t.meta["attempts"] == 1 and children(e, t) == []
    assert e.store.last_run(t.id, ("architect",))["outcome"] == "bad_output"


def test_a_proposed_rule_waits_in_needs_you(twins):
    rule = {"name": "one-time-text", "text": "One function formats times.", "why": "clock.py and report.py"}
    e = engine(twins, Architect([], {"house_rules_proposed": [rule]}))
    once(e)
    (item,) = needs.items(twins, e.store, e.board.tickets())
    assert item.ticket == "RULES" and "one-time-text" in str(item)
