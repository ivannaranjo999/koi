"""Config reload, tools, usage warnings, fallback."""


from koi.budget import Gate
from koi.engine import Engine
from koi import workflow as w

from conftest import FakeRunner
from engine_helpers import FixedBudget, happy_agent, make_engine, run_until_quiet
from workflows import old_roles


def _write_cfg(cfg, text):
    p = cfg.config_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_config_reloads_when_file_changes_and_only_then(cfg, monkeypatch):
    import os
    from koi import config as config_mod
    p = _write_cfg(cfg, f"project:\n  name: test\n  repo: {cfg.repo}\nbilling:\n  pace: even\n")
    eng = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=FixedBudget())
    loads = []
    real = config_mod.load
    monkeypatch.setattr(config_mod, "load", lambda *a, **k: (loads.append(a), real(*a, **k))[1])
    assert eng.reload_config() is False and not loads  # unchanged mtime: no load
    p.write_text(f"project:\n  name: test\n  repo: /elsewhere\nbilling:\n  pace: burst\n")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    assert eng.reload_config() is True
    assert cfg.billing.pace == "burst" and cfg.repo != __import__("pathlib").Path("/elsewhere")
    assert eng.reload_config() is False and len(loads) == 1


def test_invalid_config_keeps_old_and_notifies_once(cfg):
    import os
    p = _write_cfg(cfg, f"project:\n  name: test\n  repo: {cfg.repo}\n")
    msgs = []
    eng = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=FixedBudget(),
                 notifier=lambda m, **k: msgs.append(m))
    p.write_text("project: [unclosed\n")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    for _ in range(3):
        eng.tick()
    assert len([m for m in msgs if "invalid" in m]) == 1
    assert cfg.billing.pace == "even"


def _tools_by_role(e, tid):
    return {r["role"]: r["tool"] for r in reversed(e.store.runs(tid))}


def test_stage_tool_overrides_the_project_tool(cfg, fake_tool):
    wf = old_roles()
    wf.get("planned").tool = "fake"  # the pick-up stage is where the programmer run starts
    cfg.workflow = wf
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert _tools_by_role(e, t.id) == {"planner": "claude", "programmer": "fake", "reviewer": "claude",
                                       "tester": "claude"}


def test_project_tool_applies_and_a_stage_can_pin_claude(cfg, fake_tool):
    cfg.tool = "fake"
    wf = old_roles()
    wf.get("planned").tool = "claude"
    cfg.workflow = wf
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert _tools_by_role(e, t.id) == {"planner": "fake", "programmer": "claude", "reviewer": "fake",
                                       "tester": "fake"}


def test_unknown_tool_at_run_time_sends_ticket_to_needs_human(cfg):
    cfg.tool = "nope"  # config validation would reject this; a reloaded or hand-built config could still carry it
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e, 3)
    t = e.board.get(t.id)
    assert t.status == "needs_human"
    assert e.runner.started == [] and e.store.runs(t.id) == []  # no run record for a run that never started
    assert any("nope" in ev["message"] for ev in e.store.events(limit=50))


class UnreadableBudget:
    """Subscription-like budget whose /usage reads fail `misses` times, then succeed."""

    def __init__(self):
        self.read_failures = 0
        self.readable = False

    def gate(self, fresh=False):
        if self.readable:
            return Gate(2, "usage 10% used")
        return Gate(1, "usage unknown: running 1 agent at a time to be safe")

    def ticket_over_budget(self, tid):
        return False

    def run_budget_usd(self, tid):
        return None


def test_usage_warning_only_after_three_failed_reads_then_resolved(cfg):
    sent = []
    budget = UnreadableBudget()
    e = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=budget,
               notifier=lambda msg, *a, **k: sent.append((msg, k.get("kind"))))

    def tick_with_failures(n):
        budget.read_failures += n
        e.note_gate(budget.gate())

    tick_with_failures(1)
    tick_with_failures(1)
    assert not [m for m, _ in sent if "Can't read" in m]  # 1-2 failures: no warning
    tick_with_failures(1)
    warnings = [m for m, _ in sent if "Can't read" in m]
    assert len(warnings) == 1  # 3: warning, once
    tick_with_failures(2)
    assert len([m for m, _ in sent if "Can't read" in m]) == 1  # still one warning, not repeated

    budget.readable, budget.read_failures = True, 0
    e.note_gate(budget.gate())
    assert any("readable again" in m for m, _ in sent)
    assert sum("readable again" in m for m, _ in sent) == 1
    assert sum("Can't read" in m for m, _ in sent) == 1


def test_two_failures_then_success_never_warns(cfg):
    sent = []
    budget = UnreadableBudget()
    e = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=budget,
               notifier=lambda msg, *a, **k: sent.append((msg, k.get("kind"))))
    budget.read_failures = 2
    e.note_gate(budget.gate())
    budget.readable, budget.read_failures = True, 0
    e.note_gate(budget.gate())
    assert not [m for m, _ in sent if "Can't read" in m or "readable again" in m]


# ---- fallback tool while the usage gate is closed (T-177) ----
def _fallback_engine(cfg, fake_tool, **meta):
    cfg.fallback_tool, cfg.fallback_stages = "fake", ["planned"]
    e = make_engine(cfg, lambda role, spec: None, FixedBudget(0))
    t = e.board.create("Small", status="planned", role="programmer")
    e.board.update(t.id, **{"complexity": "small", **meta})
    return e, t


def test_fallback_runs_eligible_stage_while_gate_closed(cfg, fake_tool):
    e, t = _fallback_engine(cfg, fake_tool)
    e.tick()
    run = e.store.runs(t.id)[0]
    assert run["tool"] == "fake" and run["fallback"] == 1
    assert e.paused_until() is not None  # still paused for everything else
    assert any("fallback: Claude paused" in ev["message"] for ev in e.store.events(50))


def test_fallback_skips_sensitive_ticket(cfg, fake_tool):
    e, t = _fallback_engine(cfg, fake_tool, risk="sensitive")
    e.tick()
    assert not e.runner.started and e.paused_until() is not None


def test_fallback_off_by_default(cfg, fake_tool):
    e = make_engine(cfg, lambda role, spec: None, FixedBudget(0))
    e.board.create("Small", status="planned", role="programmer")
    e.tick()
    assert not e.runner.started and e.paused_until() is not None


def test_fallback_runs_are_excluded_from_model_learning(cfg, fake_tool):
    from koi import modelstats
    e, t = _fallback_engine(cfg, fake_tool)
    e.tick()
    run = e.store.runs(limit=5)[0]
    e.store.db.execute("UPDATE runs SET quality = 1 WHERE id = ?", (run["id"],))
    assert modelstats.scores(e.store) == {}
