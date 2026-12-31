"""T-432: only claude waits on the Claude `/usage` gate. The real loop on `tool: codex`, on a free local tool and on a
project that mixes claude with codex."""
from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest

from conftest import FakeRunner, write_result
from engine_helpers import happy_agent, run_until_quiet
from koi import autoideas, budget, config as config_mod, executors, ops, pause, projects, usage
from koi.budget import Gate
from koi.engine import Engine
from koi.engine_parts.gate import GateMixin
from koi.executors.codex import CodexExecutor
from koi.store import Store
from test_supervisor_web import HIGH, LOW, home, make_repo, standard, supervisor  # noqa: F401 - `home` is a fixture
from screens import status

NUMBERS = "week 79% used, 69% of the week passed, 10 ahead"


@pytest.fixture(autouse=True)
def no_usage_read(monkeypatch):
    """Any read of Claude's usage fails the test (a test that may read it passes its own `usage_fetch`)."""
    def refuse(*a, **k):
        pytest.fail("Claude /usage was read")
    monkeypatch.setattr(usage, "fetch", refuse)
    monkeypatch.setattr(usage, "fetch_raw", refuse)
    monkeypatch.setattr(budget.SubscriptionBudget.__init__, "__defaults__", (refuse, 60, None, None))
    ok = lambda self, workdir: executors.Usage(is_error=False, subtype="success")  # noqa: E731
    monkeypatch.setattr(CodexExecutor, "parse_usage", ok)  # the fake agent writes no codex stream


@pytest.fixture
def local_tool(fake_tool):
    """A free tool on this machine, registered as `local`."""
    fake_tool.name, fake_tool.needs = "local", executors.Needs(binary="local", billing="none")
    executors.register(fake_tool)
    executors._REGISTRY.pop("fake")
    return fake_tool


def engine(cfg, agent=happy_agent):
    """An engine with the budget koi itself picks for this config."""
    store = Store(cfg.db_path)
    return Engine(cfg, runner=FakeRunner(agent), store=store, notifier=lambda *a, **k: store.event("notice", a[0]))


def running_agent(role, spec):
    """An agent that never writes a result."""


class ClosedClaude:
    """Claude's shared budget with the week ahead of pace."""

    def __init__(self):
        self.resume = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)

    def gate(self, fresh=False):
        return Gate(0, "week pace", self.resume, kind="week_pace", numbers=NUMBERS, cause="week_pace")

    ticket_over_budget = budget.ToolOnlyBudget.ticket_over_budget
    run_budget_usd = budget.ToolOnlyBudget.run_budget_usd


def mixed(cfg, agent=happy_agent):
    """claude is the project tool; the `planned` stage runs on codex. Claude's gate is closed."""
    next(s for s in cfg.workflow.stages if s.id == "planned").tool = "codex"
    store = Store(cfg.db_path)
    return Engine(cfg, runner=FakeRunner(agent), budget=ClosedClaude(), store=store,
                  notifier=lambda *a, **k: store.event("notice", a[0]))


def test_codex_project_goes_from_idea_to_done_without_claude(cfg):
    cfg.tool = "codex"
    cfg.git.auto_merge = True
    cfg.models.tools = {"codex": {"small": "gpt-s", "medium": "gpt-m", "large": "gpt-l"}}
    e = engine(cfg)
    assert isinstance(e.budget, budget.ToolOnlyBudget)
    t = e.board.create("Job")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    runs = e.store.runs(t.id)
    assert {"builder", "reviewer"} == {r["role"] for r in runs}
    assert {r["tool"] for r in runs} == {"codex"} and {r["model"] for r in runs} <= {"gpt-s", "gpt-m", "gpt-l"}
    assert e.store.get("paused_until") is None


def test_local_project_runs_and_its_cap_holds_the_next_run(cfg, local_tool):
    cfg.tool = "local"
    cfg.git.auto_merge = True
    e = engine(cfg)
    t = e.board.create("Job")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done" and {r["tool"] for r in e.store.runs(t.id)} == {"local"}

    cfg.tool_limits = {"local": {"runs_per_day": len(e.store.runs(t.id)) + 1}}
    t2 = e.board.create("Second")
    run_until_quiet(e, 3)
    assert len(e.store.runs(t2.id)) == 1
    held = e.reasons.for_ticket(t2.id)
    assert held[0].code == "tool_gate" and held[0].text.startswith("local: ") and "Claude" not in held[0].text
    assert e.store.get("paused_until") is None  # a tool's cap is not a pause of the project


def test_mixed_project_codex_runs_while_claude_is_paused(cfg):
    e = mixed(cfg, running_agent)
    cfg.billing.max_parallel = 2
    idea = e.board.create("Idea")  # Ideas stage: claude
    built = [e.board.create(n, status="planned", role="programmer") for n in ("One", "Two", "Three")]
    e.runner.poll = lambda h, w: SimpleNamespace(running=True, exit_code=None)
    e.tick()
    e.tick()
    active = e.store.active_runs()
    assert {r["tool"] for r in active} == {"codex"} and not e.store.runs(idea.id)
    p = pause.pause_state(e.store)
    assert pause.pause_text(p).startswith("Paused: Claude week usage ahead of pace. Resuming ")
    assert pause.pause_detail(p).startswith(f"Paused by Claude week pacing ({NUMBERS}): resuming at ")
    assert "Claude week usage" in e.reasons.for_ticket(idea.id)[0].text
    assert {r.code for r in e.reasons.for_ticket(idea.id)} == {"usage_gate"}  # claude's ticket keeps the pause
    assert "paused: Claude week pace" in status(cfg, e.store, e.board, True)
    waiting = [t for t in built if t.id not in {r["ticket_id"] for r in active}]
    assert waiting  # there is no slot for all three
    for t in waiting:
        own = [r for r in e.reasons.for_ticket(t.id) if r.tickets]  # not the project-wide pause sentence
        assert own and all("Claude" not in r.text for r in own)
        assert {r.code for r in own} == {"no_slot"}  # a codex ticket names the slot it waits for


def test_mixed_project_codex_cap_does_not_name_claude(cfg, monkeypatch):
    monkeypatch.setattr(autoideas, "health_alerts", lambda cfg: [])  # `koi doctor` of a paused Claude project reads its usage
    cfg.tool_limits = {"codex": {"runs_per_day": 1}}
    e = mixed(cfg)
    Store(cfg.db_path).add_run("T-9", "programmer", "m", tool="codex")
    e.store.db.execute("UPDATE runs SET status = 'finished'")
    e.store.db.commit()
    e.board.create("Idea")
    t = e.board.create("Job", status="planned", role="programmer")
    e.tick()
    e.tick()
    own = [r.text for r in e.reasons.for_ticket(t.id) if r.tickets]  # not the project-wide pause of Claude
    assert own == ["codex: 1 runs today, limit 1 (tool_limits.codex.runs_per_day)"]


def test_a_limit_hit_by_codex_holds_codex_only(cfg):
    cfg.tool = "codex"
    e = engine(cfg)
    e._pause_on_limit(executors.Usage(), "codex")
    t = e.board.create("Job")
    e.tick()
    assert not e.store.runs(t.id) and e.store.get("paused_until") is None
    assert e.reasons.for_ticket(t.id)[0].text == "codex: usage limit reached"
    ops.resume(e.store, e.board, force=True)
    e.tick()
    assert len(e.store.runs(t.id)) == 1


def test_a_codex_run_that_ends_on_a_limit_is_not_started_again_at_once(cfg, monkeypatch):
    cfg.tool = "codex"
    monkeypatch.setattr(CodexExecutor, "parse_usage",
                        lambda self, w: executors.Usage(is_error=True, limit_hit=True, text="usage limit"))
    e = engine(cfg, lambda role, spec: write_result(spec, {"status": "failed", "summary": "limit"}))
    t = e.board.create("Job")
    run_until_quiet(e, 4)
    assert [(r["status"], r["outcome"]) for r in e.store.runs(t.id)] == [("interrupted", "limit")]
    assert e.store.get("paused_until") is None


def test_resolver_of_a_codex_project_ignores_a_claude_pause(cfg):
    cfg.tool = "codex"
    e = engine(cfg)
    GateMixin._pause_for(e, "x", None)
    assert e._resolver_blocker() is None
    e.store.set("paused", "1")
    assert e._resolver_blocker().startswith("paused")


# ------------------------------------------------------------- one `koi up` over several projects

def project(tmp_path, name, *lines):
    from koi import paths
    projects.init_project(make_repo(tmp_path, name), name)
    standard(name)
    with paths.project_config(name).open("a") as f:
        f.write("".join(f"{x}\n" for x in lines))
    return config_mod.load(name)


def test_supervisor_keeps_codex_projects_off_the_claude_budget(home, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: HIGH)  # alpha is a claude project: its doctor may read it
    project(tmp_path, "alpha")
    project(tmp_path, "beta", "tool: codex")
    sup, _ = supervisor(HIGH)
    sup.refresh_projects()
    a, b = sup.engines["alpha"], sup.engines["beta"]
    a.board.create("Idea")
    t = b.board.create("Idea")
    for _ in range(3):
        sup.tick()
    assert a.budget is sup.sub_budget and isinstance(b.budget, budget.ToolOnlyBudget)
    assert a.usage_paused() and not a.store.runs(limit=5)
    assert not b.usage_paused() and b.store.runs(t.id)


def test_supervisor_with_codex_only_never_reads_usage(home, tmp_path):  # noqa: F811
    project(tmp_path, "beta", "tool: codex")
    sup, _ = supervisor()
    sup.usage_fetch = lambda: pytest.fail("Claude /usage was read")
    sup.refresh_projects()
    t = sup.engines["beta"].board.create("Idea")
    for _ in range(3):
        sup.tick()
    assert sup.sub_budget is None and sup.engines["beta"].store.runs(t.id)


def test_a_project_switched_while_koi_runs_changes_budget(home, tmp_path):  # noqa: F811
    project(tmp_path, "beta", "tool: codex")
    sup, _ = supervisor(LOW)
    sup.refresh_projects()
    e = sup.engines["beta"]
    sup.schedule()
    assert isinstance(e.budget, budget.ToolOnlyBudget)
    e.cfg.tool = "claude"  # reload_config updates the same object
    sup.schedule()
    assert isinstance(e.budget, budget.SubscriptionBudget) and e.budget is sup.sub_budget and "beta" in e.budget._streams
    e.store.set("paused_until", (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat())
    e.cfg.tool = "codex"
    sup.schedule()
    assert isinstance(e.budget, budget.ToolOnlyBudget) and sup.sub_budget is None and not e.usage_paused()


# ------------------------------------------------------------- helpers

def test_uses_claude_looks_at_tool_fallback_and_stages(cfg):
    assert budget.uses_claude(cfg)
    cfg.tool = "codex"
    assert not budget.uses_claude(cfg)
    cfg.fallback_tool = "claude"
    assert budget.uses_claude(cfg)
    cfg.fallback_tool = ""
    cfg.workflow.stages[0].tool = "claude"
    assert budget.uses_claude(cfg)
    cfg.billing.mode = "api"
    assert isinstance(budget.make(cfg, Store(cfg.db_path)), budget.ApiBudget)


def test_pause_record_without_tool_reads_as_before_and_with_tool_names_it(cfg):
    until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    store = Store(cfg.db_path)
    store.set("paused_until", until.isoformat())

    def texts(cause, tool):
        info = pause.info_of_gate(Gate(0, "r", until, cause=cause), until, tool)
        assert ("tool" in info) == bool(tool)
        store.set("pause_info", json.dumps(info))
        p = pause.pause_state(store)
        return pause.pause_text(p, raw=True).split(". Resuming")[0].rstrip("."), pause.pause_detail(p).split(": resuming")[0]

    assert texts("week_pace", None) == ("Paused: week usage ahead of pace", "Paused by week pacing")
    assert texts("week_pace", "claude") == ("Paused: Claude week usage ahead of pace", "Paused by Claude week pacing")
    assert texts("usage_line", "claude") == ("Paused: Claude usage limit reached", "Paused by the Claude usage limit")
    assert texts("unknown_usage", "claude") == ("Paused: koi cannot read your Claude usage",) * 2
    assert texts("unknown_usage", None) == ("Paused: koi cannot read your usage",) * 2
    assert texts("usage_pause", "claude") == ("Paused for Claude usage", "Paused for Claude usage")
    assert texts("week_pace", "codex")[1] == "Paused by codex week pacing"
