"""Model learning: scores, choose, engine integration and quality signals (T-075)."""

import datetime as dt
import sqlite3

from koi import modelstats
from koi.config import LearningConfig, ModelsConfig
from koi.store import Store
from test_engine import happy_agent, make_engine, run_until_quiet

MODELS = ["haiku", "sonnet", "opus"]
NOW = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)


def add(store, model, good, n, cost=0.1, days_ago=1, role="programmer", cx="medium", risk="normal"):
    for _ in range(n):
        rid = store.add_run("T-001", role, model, complexity=cx, risk=risk)
        ts = (NOW - dt.timedelta(days=days_ago)).isoformat()
        store.update_run(rid, started_at=ts, cost_usd=cost, status="finished")
        store.set_quality(rid, 1 if good else 0)


def history(store, haiku=(9, 1), sonnet=(10, 0), hcost=0.1, scost=0.4, **kw):
    add(store, "haiku", True, haiku[0], hcost, **kw); add(store, "haiku", False, haiku[1], hcost, **kw)
    add(store, "sonnet", True, sonnet[0], scost, **kw); add(store, "sonnet", False, sonnet[1], scost, **kw)


def pick(store, risk="normal", default=1, roll=1.0, failures=0, cfg=None, **kw):
    table = modelstats.scores(store, NOW, 30)
    return modelstats.choose(table, "claude", "programmer", "medium", risk, MODELS, default,
                             cfg or LearningConfig(**kw), roll, failures)


def test_old_database_is_migrated(tmp_path):
    p = tmp_path / "old.db"
    db = sqlite3.connect(p)
    db.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL, role TEXT NOT NULL,"
               " model TEXT, status TEXT NOT NULL DEFAULT 'running', handle TEXT, workdir TEXT, started_at TEXT NOT NULL,"
               " ended_at TEXT, cost_usd REAL DEFAULT 0, input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,"
               " cache_read_tokens INTEGER DEFAULT 0, num_turns INTEGER DEFAULT 0, session_id TEXT, outcome TEXT, summary TEXT)")
    db.execute("INSERT INTO runs (ticket_id, role, model, started_at) VALUES ('T-1', 'programmer', 'haiku', 'x')")
    db.commit(); db.close()
    s = Store(p)
    row = s.runs()[0]
    assert row["quality"] is None and row["model_reason"] is None
    rid = s.add_run("T-2", "planner", "sonnet", complexity="small", risk="normal", model_reason="why")
    assert s.run(rid)["tool"] == "claude" and s.run(rid)["model_reason"] == "why"
    assert s.last_run("T-2", "planner")["id"] == rid


def test_cheaper_model_chosen_within_threshold(tmp_path):
    s = Store(tmp_path / "k.db")
    history(s)  # haiku 90% vs sonnet 100%: exactly within 0.10
    c = pick(s)
    assert c.tier == 0 and c.kind == "learned" and "haiku 90% vs sonnet 100%" in c.reason and "n=10" in c.reason


def test_cheaper_model_not_chosen_when_too_much_worse(tmp_path):
    s = Store(tmp_path / "k.db")
    history(s, haiku=(7, 3))
    assert pick(s).tier == 1


def test_thin_data_falls_back(tmp_path):
    s = Store(tmp_path / "k.db")
    history(s, haiku=(3, 0))
    assert pick(s) is None
    assert pick(Store(tmp_path / "e.db")) is None


def test_sensitive_never_downgrades_or_explores(tmp_path):
    s = Store(tmp_path / "k.db")
    history(s, risk="sensitive")
    assert pick(s, risk="sensitive", roll=0.0, explore_rate=1.0) is None  # only sonnet qualifies
    add(s, "opus", True, 6, 0.9, risk="sensitive")
    c = pick(s, risk="sensitive", roll=0.0, explore_rate=1.0)
    assert c.tier >= 1


def test_explore_one_tier_down_only_when_default_is_known(tmp_path):
    s = Store(tmp_path / "k.db")
    add(s, "sonnet", True, 6)
    c = pick(s, roll=0.05)
    assert c.kind == "explore" and c.tier == 0
    assert pick(s, roll=0.5) is None
    assert pick(s, roll=0.05, failures=1) is None


def test_recency_weighting(tmp_path):
    s = Store(tmp_path / "k.db")
    add(s, "haiku", False, 10, days_ago=300)
    add(s, "haiku", True, 10, days_ago=1)
    add(s, "sonnet", True, 10)
    t = modelstats.scores(s, NOW, 30)
    assert t[("claude", "programmer", "medium", "normal", "haiku")].rate > 0.99
    assert pick(s).tier == 0  # old failures hardly count
    flat = modelstats.scores(s, NOW, 100000)
    assert flat[("claude", "programmer", "medium", "normal", "haiku")].rate < 0.51


def test_unjudged_runs_are_ignored(tmp_path):
    s = Store(tmp_path / "k.db")
    s.add_run("T-1", "programmer", "haiku")
    assert modelstats.scores(s, NOW) == {}


# ------------------------------------------------------------------ engine
def seed(e, **kw):
    history(e.store, **kw)
    # fresh timestamps so the weights are ~1
    e.store.db.execute("UPDATE runs SET started_at = ?", (dt.datetime.now(dt.timezone.utc).isoformat(),))
    e.store.db.commit()


def test_engine_uses_learned_model_and_records_reason(cfg, cost_bias):
    e = make_engine(cfg, happy_agent)
    seed(e, cx="small")
    t = e.board.create("X", complexity="small", role="programmer")
    e._explore_roll = lambda: 1.0
    # default for small programmer is haiku already; use medium to see a downgrade
    seed(e, cx="medium")
    t = e.board.create("Y", complexity="medium")
    model, why = e.choose_model(t, "programmer")
    assert model == "haiku" and why.startswith("learned:")
    rid = e.start_run(t, "programmer")
    row = e.store.run(rid)
    assert row["model"] == "haiku" and row["model_reason"] == why
    assert row["complexity"] == "medium" and row["risk"] == "normal" and row["tool"] == "claude"


def test_engine_default_disabled_fixed_and_floors(cfg, cost_bias):
    e = make_engine(cfg, happy_agent)
    e._explore_roll = lambda: 1.0
    seed(e)
    t = e.board.create("Y", complexity="medium")
    cfg.models.learning.enabled = False
    model, why = e.choose_model(t, "programmer")
    assert model == "sonnet" and why.startswith("default routing")
    cfg.models.learning.enabled = True
    fixed = e.board.create("F", complexity="medium", model="opus")
    assert e.choose_model(fixed, "programmer") == ("opus", "fixed by ticket")
    t2 = e.board.update(t.id, attempts=2)  # escalation floor: default is opus, learned never lowers it
    assert e.choose_model(t2, "programmer")[0] == "opus"
    t3 = e.board.update(t.id, attempts=0, min_tier="large")
    assert e.choose_model(t3, "programmer")[0] == "opus"
    s = e.board.create("S", complexity="medium", risk="sensitive")
    assert e.choose_model(s, "programmer")[0] == "sonnet"  # history has no sensitive rows


def test_old_config_without_learning_block():
    from koi.config import _build_models
    m = _build_models({"escalate_after": 1})
    assert m.learning.enabled and m.learning.max_worse == 0.10 and m.learning.min_samples == 5
    assert _build_models({"learning": {"min_samples": 2}}).learning.min_samples == 2


def quality(e):
    return {(r["role"], r["id"]): r["quality"] for r in e.store.runs(limit=100)}


def by_role(e, role):
    return [r["quality"] for r in reversed(e.store.runs(limit=100)) if r["role"] == role]


def test_quality_is_good_after_merge(cfg):
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.tickets()[0].status == "done"
    assert all(r["quality"] == 1 for r in e.store.runs())
    assert all(r["model_reason"] for r in e.store.runs())


def test_quality_on_bounce_and_tester_failure(cfg):
    e = make_engine(cfg, lambda role, spec: happy_agent(role, spec, ["changes", "approve"]))
    e.board.create("Add feature")
    for _ in range(8):
        e.tick()
        if len(by_role(e, "programmer")) >= 2:
            break
    assert by_role(e, "programmer")[0] == 0  # bounced by the reviewer
    assert by_role(e, "reviewer")[0] is None  # the reviewer was right

    e2 = make_engine(cfg, happy_agent)
    t = e2.board.create("X", status="testing")
    for role in ("programmer", "reviewer"):
        e2.store.update_run(e2.store.add_run(t.id, role, "sonnet"), status="finished")
    e2._bounce(t, "tests failed")
    e2._judge(t.id, "reviewer", 0)
    for role in ("programmer", "reviewer"):
        assert e2.store.last_run(t.id, role)["quality"] == 0


def test_quality_on_failure_replan_and_interrupt(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("X", status="in_progress", role="programmer")
    a = e.store.add_run(t.id, "programmer", "sonnet")
    e.store.update_run(a, status="failed")
    e._fail(t, "programmer", "boom")
    assert e.store.run(a)["quality"] == 0
    i = e.store.add_run(t.id, "programmer", "sonnet")
    e.store.update_run(i, status="interrupted")
    e._judge(t.id, "programmer", 0)
    assert e.store.run(i)["quality"] is None
    p = e.store.add_run(t.id, "planner", "sonnet")
    e.store.update_run(p, status="finished")
    e._replan(e.board.get(t.id), "stuck")
    assert e.store.run(p)["quality"] == 0


def test_set_quality_only_downgrades(tmp_path):
    s = Store(tmp_path / "k.db")
    r = s.add_run("T-1", "programmer", "haiku")
    s.set_quality(r, 1); s.set_quality(r, 0)
    assert s.run(r)["quality"] == 0
    s.set_quality(r, 1)
    assert s.run(r)["quality"] == 0


# --- turn budgets and out-of-turns runs (T-281) ---

def add_turns(store, turns, role="programmer", cx="medium", model="sonnet", outcome="success", days_ago=1):
    for n in turns:
        rid = store.add_run("T-001", role, model, complexity=cx)
        store.update_run(rid, started_at=(NOW - dt.timedelta(days=days_ago)).isoformat(), status="finished",
                         num_turns=n, outcome=outcome)


def test_turn_cap_without_history_uses_complexity_factor(tmp_path):
    from koi.config import LimitsConfig
    s, lim = Store(tmp_path / "k.db"), LimitsConfig()
    assert modelstats.turn_cap(s, "programmer", "small", 30, lim, NOW)[0] == 30
    assert modelstats.turn_cap(s, "programmer", "medium", 30, lim, NOW)[0] == 38
    assert modelstats.turn_cap(s, "uiux", "small", 30, lim, NOW)[0] == 45


def test_turn_cap_grows_with_p90_and_is_bounded(tmp_path):
    from koi.config import LimitsConfig
    s, lim = Store(tmp_path / "k.db"), LimitsConfig()
    add_turns(s, [20, 22, 24, 26, 28, 30, 32, 34, 36, 40])
    assert modelstats.turn_cap(s, "programmer", "medium", 30, lim, NOW)[0] == 45  # ceil(1.25 * 36)
    add_turns(s, [200] * 5, outcome="max_turns")  # ran-out runs count with their turns...
    assert modelstats.turn_cap(s, "programmer", "medium", 30, lim, NOW)[0] == 90  # ...but 3x base is the ceiling
    assert modelstats.turn_cap(s, "programmer", "medium", 30, LimitsConfig(max_turns_cap=60), NOW)[0] == 60
    assert modelstats.turn_cap(s, "programmer", "medium", 30, LimitsConfig(learn_turns=False), NOW)[0] == 30
    s2 = Store(tmp_path / "k2.db")
    add_turns(s2, [5] * 6)
    assert modelstats.turn_cap(s2, "programmer", "medium", 30, lim, NOW)[0] == 30  # never below base
    old = Store(tmp_path / "k3.db")
    add_turns(old, [50] * 6, days_ago=90)
    assert modelstats.turn_cap(old, "programmer", "medium", 30, lim, NOW)[0] == 38  # too old: no history


def test_out_of_turns_runs_do_not_lower_quality(tmp_path):
    s = Store(tmp_path / "k.db")
    add(s, "sonnet", True, 5)
    before = modelstats.scores(s, NOW, 30)[("claude", "programmer", "medium", "normal", "sonnet")]
    add(s, "sonnet", False, 4)
    for r in s.db.execute("SELECT id FROM runs WHERE quality = 0").fetchall():
        s.update_run(r["id"], outcome="max_turns")
    after = modelstats.scores(s, NOW, 30)[("claude", "programmer", "medium", "normal", "sonnet")]
    assert (after.rate, after.samples) == (before.rate, before.samples)


def test_model_that_runs_out_of_turns_is_not_routed_down_to(tmp_path):
    s = Store(tmp_path / "k.db")
    history(s)  # haiku 90% vs sonnet 100%: haiku would win on cost
    assert pick(s).tier == 0
    add_turns(s, [30] * 12, model="haiku", outcome="max_turns_continue")
    stuck = modelstats.out_of_turns(s, NOW)
    table = modelstats.scores(s, NOW, 30)
    c = modelstats.choose(table, "claude", "programmer", "medium", "normal", MODELS, 1, LearningConfig(), 1.0, 0, stuck)
    assert c.tier == 1 and "skipped haiku: ran out of turns" in c.reason
    rep = modelstats.report(s, type("C", (), {"models": ModelsConfig(),
                                              "roles": {}})(), NOW)
    assert any(r["model"] == "haiku" and r["out_of_turns"] == 12 for r in rep["rows"])
    assert "no turns" in modelstats.report_text(rep)


def test_no_lower_keeps_the_default_tier(tmp_path):
    store = Store(tmp_path / "k.db")
    history(store)
    table = modelstats.scores(store, NOW, 30)

    def choose(**kw):
        return modelstats.choose(table, "claude", "programmer", "medium", "normal", MODELS, 1, LearningConfig(), 0.0, **kw)
    assert choose().tier == 0
    assert choose(no_lower=True) is None  # neither learned down nor explored down
