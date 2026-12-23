"""`local-ai` through the engine: primary tool, stage tool, cap, fallback, resolver, and one real run.sh."""
import os

import pytest

from koi import modelstats
from koi.runners.local import LocalRunner

from codex_e2e_helpers import FAKE_DIR, codex_engine, planned, run_stage, seen_by_codex
from engine_helpers import FixedBudget, make_engine

MODEL = "qwen2.5-coder:14b"


@pytest.fixture
def specs():
    return []


def engine(cfg, specs, allowed=0):
    cfg.local.model = MODEL
    return make_engine(cfg, lambda role, spec: specs.append(spec), FixedBudget(allowed))


def test_primary_tool_ignores_the_claude_gate_and_stops_at_its_cap(cfg, specs):
    cfg.tool = "local-ai"
    cfg.tool_limits = {"local-ai": {"runs_per_day": 1}}
    e = engine(cfg, specs)
    a, b = planned(e, model="opus"), planned(e)
    e.tick()
    assert [s.ticket_id for s in specs] == [a.id]
    run = e.store.runs(a.id)[0]
    assert (run["tool"], run["model"], run["model_reason"]) == ("local-ai", MODEL, "local-ai: local.model")
    assert specs[0].env["KOI_LOCAL_MODEL"] == MODEL and specs[0].env["KOI_TICKET"] == a.id
    assert specs[0].env["KOI_LOCAL_BASE_URL"] == "http://host.docker.internal:11434/v1"  # docker is the default runner
    assert specs[0].secret_env == [] and specs[0].auth_files == []
    assert e.paused_until() is None and not e.store.runs(b.id)
    assert any("tool_limits.local-ai.runs_per_day" in ev["message"] for ev in e.store.events(50))


def test_stage_tool(cfg, specs):
    from dataclasses import replace
    cfg.workflow.stages = [replace(s, tool="local-ai") if s.id == "planned" else s for s in cfg.workflow.stages]
    e = engine(cfg, specs)
    planned(e)
    e.tick()
    assert [s.tool for s in specs] == ["local-ai"] and specs[0].model == MODEL


def test_other_tools_get_nothing_of_it(cfg, specs, monkeypatch):
    monkeypatch.setenv("KOI_LOCAL_API_KEY", "k")
    e = engine(cfg, specs, allowed=2)
    planned(e)
    e.tick()
    assert specs[0].tool == "claude" and "KOI_LOCAL_API_KEY" not in specs[0].secret_env
    assert not any(k.startswith("KOI_LOCAL") for k in specs[0].env)


def fallback_engine(cfg, specs):
    cfg.fallback_tool, cfg.fallback_stages = "local-ai", ["planned"]
    return engine(cfg, specs)


def test_fallback_for_small_tickets_never_sensitive(cfg, specs):
    cfg.billing.max_parallel = 4
    e = fallback_engine(cfg, specs)
    small, risky, big = planned(e), planned(e, risk="sensitive"), planned(e)
    e.board.update(big.id, complexity="medium")
    e.tick()
    assert [s.ticket_id for s in specs] == [small.id] and specs[0].model == MODEL
    assert e.store.runs(small.id)[0]["fallback"] == 1
    assert not e.store.runs(risky.id) and not e.store.runs(big.id)


def test_fallback_stops_at_the_cap(cfg, specs):
    cfg.billing.max_parallel = 4
    cfg.tool_limits = {"local-ai": {"runs_per_day": 1}}
    e = fallback_engine(cfg, specs)
    planned(e), planned(e)
    e.tick()
    assert len(specs) == 1


def test_resolver_is_not_held_by_the_claude_gate(cfg, specs):
    e = engine(cfg, specs)
    assert e._resolver_blocker() == "no free slot or budget"
    cfg.tool = "local-ai"
    assert e._resolver_blocker() is None
    cfg.tool_limits = {"local-ai": {"runs_per_day": 1}}
    e.store.add_run("T-9", "resolver", MODEL, tool="local-ai")
    e.store.db.execute("UPDATE runs SET status = 'finished'")
    assert e._resolver_blocker() == "no free slot or budget"


def test_real_run_script_with_a_fake_codex(cfg, monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKE_DIR}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("KOI_LOCAL_API_KEY", "k3y")
    cfg.tool, cfg.runner.kind, cfg.local.model = "local-ai", "local", MODEL
    e = codex_engine(cfg, LocalRunner(), FixedBudget(0))
    run = run_stage(e, planned(e).id)
    assert (run["tool"], run["status"], run["outcome"], run["cost_usd"]) == ("local-ai", "finished", "success", 0)
    seen = seen_by_codex(run)
    assert seen["model"] == MODEL and seen["claude_secrets"] == [] and not seen["openai_key_set"]
    assert 'model_providers.koi_local.base_url="http://localhost:11434/v1"' in seen["argv"]
    assert 'model_providers.koi_local.env_key="KOI_LOCAL_API_KEY"' in seen["argv"] and "k3y" not in str(seen["argv"])
    e.store.db.execute("UPDATE runs SET quality = 1 WHERE id = ?", (run["id"],))
    assert not any(k[0] == "claude" for k in modelstats.scores(e.store))  # never teaches Claude's table
